from datetime import UTC, datetime
from functools import partial

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query, Session

from .. import models, oauth2, schemas, utils
from ..database import get_db


router = APIRouter(tags=["users"])


@router.get("/me", response_model=schemas.AccountOut)
def get_account(user: models.Employee = Depends(oauth2.get_current_user), db: Session = Depends(get_db)):
    tenant = db.get(models.Tenant, user.tenant_id)
    return {"user": user, "workspace_name": tenant.name, "domain": tenant.domain, "google_linked": bool(user.google_sub)}


def create_user(user: schemas.UserCreate, caller: models.Employee, db: Session):
    email = user.email.lower()
    domain = email.rsplit("@", 1)[1]
    tenant = db.get(models.Tenant, caller.tenant_id)
    if domain != tenant.domain:
        raise HTTPException(
            status_code=422,
            detail=f"Use a work email ending in @{tenant.domain}",
        )

    role = db.query(models.Role).filter(models.Role.role_name == user.role).one()
    temporary_password, expires_at = utils.generate_temporary_password()
    new_user = models.Employee(
        name=user.name.strip(),
        email=email,
        password_hash=utils.hash(temporary_password),
        role_id=role.id,
        tenant_id=caller.tenant_id,
        status=schemas.UserStatus.INACTIVE,
        temporary_password_expires_at=expires_at,
    )

    try:
        db.add(new_user)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email is already registered")

    return {"user": new_user, "temporary_password": temporary_password}


def get_user_creator(db: Session = Depends(get_db)):
    return partial(create_user, db=db)


@router.post("/admin/add_user", status_code=status.HTTP_201_CREATED, response_model=schemas.TemporaryPasswordOut)
def admin_add_user(
    user: schemas.UserCreate,
    admin: models.Employee = Depends(oauth2.get_admin_user),
    add_user=Depends(get_user_creator),
):
    if user.role == schemas.RoleName.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This route cannot create admins")
    return add_user(user, admin)


@router.post("/coordinator/add_user", status_code=status.HTTP_201_CREATED, response_model=schemas.TemporaryPasswordOut)
def coordinator_add_user(
    user: schemas.UserCreate,
    caller: models.Employee = Depends(oauth2.get_current_user),
    add_user=Depends(get_user_creator),
):
    allowed_roles = (schemas.RoleName.MEMBER, schemas.RoleName.VIEWER)
    if caller.role != schemas.RoleName.COORDINATOR or user.role not in allowed_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only coordinators can add members and viewers here")
    return add_user(user, caller)


@router.get("/admin/users", response_model=list[schemas.UserOut])
def get_users(admin: models.Employee = Depends(oauth2.get_admin_user), db: Session = Depends(get_db)):
    users = db.query(models.Employee).filter(models.Employee.tenant_id == admin.tenant_id)
    return users.order_by(models.Employee.id).all()


def get_employee_query(
    user_id: int,
    admin: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    query = db.query(models.Employee).filter(
        models.Employee.id == user_id,
        models.Employee.tenant_id == admin.tenant_id,
        models.Employee.role_id != admin.role_id,
    )
    employee = query.first()
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found")
    return query, employee


@router.post("/admin/users/{user_id}/password_reset", status_code=status.HTTP_202_ACCEPTED)
def send_password_reset(
    request: Request,
    background_tasks: BackgroundTasks,
    target: tuple[Query, models.Employee] = Depends(get_employee_query),
    db: Session = Depends(get_db),
):
    employee_query, _ = target
    employee = employee_query.populate_existing().with_for_update().first()
    if employee is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found")
    if employee.status != schemas.UserStatus.ACTIVE:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only active employees can reset passwords")

    token, reset_id = oauth2.create_password_reset_token(employee.id, employee.token_version)
    employee.password_reset_id = reset_id
    email = employee.email
    db.commit()
    reset_page = str(request.url_for("reset_password_page"))
    background_tasks.add_task(utils.send_password_reset_link, email, token, reset_page)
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
    employee_query.filter(models.Employee.status != schemas.UserStatus.DISABLED).update({
        models.Employee.status: schemas.UserStatus.DISABLED,
        models.Employee.token_version: models.Employee.token_version + 1,
    }, synchronize_session=False)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post("/admin/add_user/linkshare", status_code=status.HTTP_201_CREATED)
def add_linkshare(
    user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    raise HTTPException(status_code=501, detail="Viewer sharing is not ready yet")



