import os
from datetime import UTC, datetime, timedelta

import ulid
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pika.exceptions import AMQPError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Query, Session

from .. import models, oauth2, schemas, utils
from ..database import commit_or_conflict, first_or_404, get_db
from ..queueing import publish_event


router = APIRouter(tags=["users"])


@router.get("/me", response_model=schemas.AccountOut)
def get_account(current_user: models.Employee = Depends(oauth2.get_current_user), db: Session = Depends(get_db)):
    tenant = db.get(models.Tenant, current_user.tenant_id)
    return {"user": current_user, "workspace_name": tenant.name, "domain": tenant.domain, "google_linked": bool(current_user.google_sub)}


def create_user(user_data: schemas.UserCreate, current_user: models.Employee, db: Session, request: Request):
    email = user_data.email.lower()
    domain = email.rsplit("@", 1)[1]
    tenant = db.get(models.Tenant, current_user.tenant_id)
    if domain != tenant.domain:
        raise HTTPException(
            status_code=422,
            detail=f"Use a work email ending in @{tenant.domain}",
        )

    role = db.query(models.Role).filter(models.Role.role_name == user_data.role).one()
    temporary_password, expires_at = utils.generate_temporary_password()
    employee = models.Employee(
        name=user_data.name.strip(),
        email=email,
        password_hash=utils.hash(temporary_password),
        role_id=role.id,
        tenant_id=current_user.tenant_id,
        status=schemas.UserStatus.INACTIVE,
        temporary_password_expires_at=expires_at,
    )

    db.add(employee)
    commit_or_conflict(db, "This email is already registered")

    event = {
        "event_id": str(ulid.new()),
        "type": "user.invited",
        "company_id": current_user.tenant_id,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "actor_id": current_user.id, "recipient_id": employee.id,
            "recipient_email": employee.email, "recipient_name": employee.name,
            "email_link": str(request.base_url).rstrip("/") + "/sign-in",
        },
    }
    try:
        publish_event(event, priority=5)
    except (AMQPError, OSError) as error:
        db.execute(insert(models.EmailLog).values(
            event_id=event["event_id"], recipient=employee.email, template=event["type"],
            priority=5, attempt=0, status="failed", last_response=str(error)[:500], event_payload=event,
        ).on_conflict_do_nothing(index_elements=[models.EmailLog.event_id]))
        db.commit()

    return {"user": employee, "temporary_password": temporary_password}


@router.post("/admin/add_user", status_code=status.HTTP_201_CREATED, response_model=schemas.TemporaryPasswordOut)
def admin_add_user(
    user_data: schemas.UserCreate,
    request: Request,
    current_user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    oauth2.check_role(
        user_data.role, oauth2.NON_ADMIN_ROLES,
        "This route cannot create admins",
    )
    return create_user(user_data, current_user, db, request)


@router.post("/coordinator/add_user", status_code=status.HTTP_201_CREATED, response_model=schemas.TemporaryPasswordOut)
def coordinator_add_user(
    user_data: schemas.UserCreate,
    request: Request,
    current_user: models.Employee = Depends(oauth2.require_roles(
        schemas.RoleName.COORDINATOR,
        detail="Only coordinators can add members and viewers here",
    )),
    db: Session = Depends(get_db),
):
    allowed_roles = (schemas.RoleName.MEMBER, schemas.RoleName.VIEWER)
    oauth2.check_role(
        user_data.role, allowed_roles,
        "Only coordinators can add members and viewers here",
    )
    return create_user(user_data, current_user, db, request)


@router.get("/admin/users", response_model=list[schemas.UserOut])
def get_users(current_user: models.Employee = Depends(oauth2.get_admin_user), db: Session = Depends(get_db)):
    employee_query = db.query(models.Employee).filter(models.Employee.tenant_id == current_user.tenant_id)
    return employee_query.order_by(models.Employee.id).all()


def get_employee_query(
    user_id: int,
    current_user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    employee_query = db.query(models.Employee).filter(
        models.Employee.id == user_id,
        models.Employee.tenant_id == current_user.tenant_id,
        models.Employee.role_id != current_user.role_id,
    )
    employee = first_or_404(employee_query, "Employee not found")
    return employee_query, employee


@router.post("/admin/users/{user_id}/password_reset", status_code=status.HTTP_202_ACCEPTED)
def send_password_reset(
    request: Request,
    target: tuple[Query, models.Employee] = Depends(get_employee_query),
    current_user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    employee_query, _ = target
    employee = first_or_404(employee_query.populate_existing().with_for_update(), "Employee not found")
    if employee.status != schemas.UserStatus.ACTIVE:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only active employees can reset passwords")

    now = datetime.now(UTC)
    token, reset_id = oauth2.create_password_reset_token(employee.id, employee.token_version)
    employee.password_reset_id = reset_id
    reset_page = os.getenv("SNIP_PASSWORD_RESET_URL") or str(request.url_for("reset_password_page"))
    event = {
        "event_id": str(ulid.new()),
        "type": "password.reset_requested",
        "company_id": employee.tenant_id,
        "occurred_at": now.isoformat(),
        "payload": {
            "actor_id": current_user.id, "recipient_id": employee.id, "recipient_email": employee.email,
            "email_link": f"{reset_page}#token={token}", "reset_id": reset_id,
            "token_version": employee.token_version,
            "expires_at": (now + timedelta(minutes=oauth2.PASSWORD_RESET_EXPIRE_MINUTES)).isoformat(),
        },
    }
    db.commit()
    try:
        publish_event(event, priority=9)
    except (AMQPError, OSError):
        raise HTTPException(status_code=503, detail="Password reset email could not be queued. Request a new reset link.")
    return {"message": "Password reset email queued"}


@router.post("/admin/users/{user_id}/temporary_password", response_model=schemas.TemporaryPasswordOut)
def reissue_temporary_password(
    target: tuple[Query, models.Employee] = Depends(get_employee_query),
    db: Session = Depends(get_db),
):
    employee_query, employee = target
    temporary_password, expires_at = utils.generate_temporary_password()
    password_hash = utils.hash(temporary_password)

    updated = employee_query.filter(
        models.Employee.status == schemas.UserStatus.INACTIVE,
        models.Employee.temporary_password_expires_at <= datetime.now(UTC),
    ).update({
        models.Employee.password_hash: password_hash,
        models.Employee.temporary_password_expires_at: expires_at,
        models.Employee.token_version: models.Employee.token_version + 1,
    }, synchronize_session=False)

    if not updated:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only expired temporary passwords can be replaced")

    db.commit()
    return {"user": employee, "temporary_password": temporary_password}


@router.patch("/admin/users/{user_id}/disable", status_code=status.HTTP_204_NO_CONTENT)
def disable_user(
    target: tuple[Query, models.Employee] = Depends(get_employee_query),
    db: Session = Depends(get_db),
):
    employee_query, _ = target
    employee_query.filter(models.Employee.status == schemas.UserStatus.ACTIVE).update({
        models.Employee.status: schemas.UserStatus.DISABLED,
        models.Employee.token_version: models.Employee.token_version + 1,
    })
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/admin/users/{user_id}/enable", status_code=status.HTTP_204_NO_CONTENT)
def enable_user(
    target: tuple[Query, models.Employee] = Depends(get_employee_query),
    db: Session = Depends(get_db),
):
    employee_query, _ = target
    employee_query.filter(models.Employee.status == schemas.UserStatus.DISABLED).update({
        models.Employee.status: schemas.UserStatus.ACTIVE,
        models.Employee.token_version: models.Employee.token_version + 1,
    })
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/admin/add_user/linkshare", status_code=status.HTTP_201_CREATED)
def add_linkshare(
    data: schemas.LinkShareCreate,
    request: Request,
    current_user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    end_date = utils.as_utc(data.end_date)
    now = datetime.now(UTC)
    if end_date <= now:
        raise HTTPException(status_code=422, detail="Share expiration must be in the future")

    link = first_or_404(
        db.query(models.Link).join(models.Workspace).filter(
            models.Link.id == data.link_id, models.Workspace.tenant_id == current_user.tenant_id,
            models.Link.trashed_at.is_(None),
        ).with_for_update(of=models.Link), "Link not found",
    )
    viewer = first_or_404(
        db.query(models.Employee).join(models.Role).filter(
            models.Employee.id == data.viewer_id, models.Employee.tenant_id == current_user.tenant_id,
            models.Employee.status == schemas.UserStatus.ACTIVE, models.Role.role_name == schemas.RoleName.VIEWER,
        ), "Active viewer not found",
    )

    share = db.get(models.Linkshare, (link.id, viewer.id), with_for_update=True)
    if share is None:
        share = models.Linkshare(link_id=link.id, viewer_id=viewer.id, end_date=end_date, event_id=str(ulid.new()))
        db.add(share)
    elif share.end_date != end_date or not share.event_id:
        share.end_date = end_date
        share.event_id = str(ulid.new())

    event = {
        "event_id": share.event_id,
        "type": "link.shared",
        "company_id": current_user.tenant_id,
        "occurred_at": now.isoformat(),
        "payload": {
            "actor_id": current_user.id, "sender_name": current_user.name,
            "recipient_id": viewer.id, "recipient_email": viewer.email,
            "link_id": link.id, "short_url": link.short_url, "end_date": end_date.isoformat(),
            "link": "/home#shared-links",
            "email_link": str(request.base_url).rstrip("/") + "/home#shared-links",
        },
    }
    commit_or_conflict(db, "Could not share this link")

    try:
        publish_event(event)
    except (AMQPError, OSError):
        raise HTTPException(status_code=503, detail="Share saved. Retry with the same expiration to queue its notification.")

    return {"event_id": event["event_id"], "link_id": data.link_id, "viewer_id": data.viewer_id, "end_date": end_date}


@router.get("/shared-links", response_model=list[schemas.SharedLinkOut])
def get_shared_links(
    user: models.Employee = Depends(oauth2.require_roles(schemas.RoleName.VIEWER)),
    db: Session = Depends(get_db),
):
    rows = db.query(models.Link, models.Linkshare.end_date).join(
        models.Linkshare, models.Linkshare.link_id == models.Link.id,
    ).join(models.Workspace, models.Link.workspace_id == models.Workspace.id).filter(
        models.Workspace.tenant_id == user.tenant_id, models.Linkshare.viewer_id == user.id,
        models.Linkshare.end_date > datetime.now(UTC), models.Link.trashed_at.is_(None),
    ).order_by(models.Link.id.desc()).all()
    return [
        {"id": link.id, "short_url": link.short_url, "original_url": link.original_url, "clicks": link.clicks, "end_date": end_date}
        for link, end_date in rows
    ]



