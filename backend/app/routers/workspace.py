from fastapi import APIRouter, Depends, HTTPException, status
from psycopg2.errors import UniqueViolation
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas, utils
from ..database import get_db


router = APIRouter(tags=["workspaces"])


def workspaces_for_user(user: models.Employee, db: Session):
    workspaces = db.query(models.Workspace).filter_by(tenant_id=user.tenant_id)
    if user.role in (schemas.RoleName.ADMIN, schemas.RoleName.COORDINATOR):
        return workspaces
    if user.role == schemas.RoleName.MEMBER:
        return workspaces.join(models.WorkspaceMember).filter(models.WorkspaceMember.user_id == user.id)
    raise HTTPException(status_code=403, detail="Workspace access is required")


@router.get("/workspaces", response_model=list[schemas.WorkspaceOut])
def get_workspaces(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    return (workspaces_for_user(user, db)
            .order_by(models.Workspace.name, models.Workspace.id).all())


@router.get("/workspaces/{workspace_id}/links", response_model=list[schemas.LinkListItem])
def get_workspace_links(
    workspace_id: int,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    workspace = workspaces_for_user(user, db).filter(models.Workspace.id == workspace_id).first()
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")

    links = (
        db.query(models.Link, models.Employee.name)
        .join(models.Employee, models.Link.created_by == models.Employee.id)
        .filter(models.Link.workspace_id == workspace.id)
        .order_by(models.Link.id.desc()).all()
    )
    return [
        {**schemas.LinkOut.model_validate(link).model_dump(), "owner_name": owner_name, "clicks": link.clicks}
        for link, owner_name in links
    ]


@router.post("/company_registration", status_code=status.HTTP_201_CREATED, response_model=schemas.CompanyRegistered)
def company_registration(registration: schemas.CompanyRegistration, db: Session = Depends(get_db)):
    email = registration.email.lower()
    domain = email.rsplit("@", 1)[1]
    if domain in ["gmail.com", "icloud.com", "outlook.com", "email.com"]:
        raise HTTPException(status_code=422, detail="Use your company email address to register a company")

    admin_role = db.query(models.Role).filter(models.Role.role_name == schemas.RoleName.ADMIN).one()
    tenant = models.Tenant(name=registration.tenant_name.strip(), domain=domain)
    password_hash = utils.hash(registration.password)
    try:
        db.add(tenant)
        db.flush()

        admin = models.Employee(
            name=registration.name.strip(), email=email, password_hash=password_hash,
            status=schemas.UserStatus.ACTIVE, role_id=admin_role.id, tenant_id=tenant.id,
        )
        db.add(admin)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email domain already has a company",
        )

    return {"tenant": tenant, "admin": admin}


@router.post("/create/createworkspace", status_code=status.HTTP_201_CREATED, response_model=schemas.WorkspaceOut)
def create_workspace(
    workspace: schemas.WorkspaceCreate,
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    if user.role not in (schemas.RoleName.ADMIN, schemas.RoleName.COORDINATOR):
        raise HTTPException(status_code=403, detail="Admin or coordinator access is required")

    new_workspace = models.Workspace(
        name=workspace.name.strip(),
        tenant_id=user.tenant_id,
        created_by=user.id,
    )
    db.add(new_workspace)
    db.commit()
    db.refresh(new_workspace)
    return new_workspace


@router.post("/workspace/add_member", status_code=status.HTTP_201_CREATED, response_model=schemas.WorkspaceMemberOut)
def add_workspace_member(
    member: schemas.WorkspaceMemberCreate,
    coordinator: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    if coordinator.role != schemas.RoleName.COORDINATOR:
        raise HTTPException(status_code=403, detail="Coordinator access is required")

    workspace = db.query(models.Workspace).filter_by(id=member.workspace_id, tenant_id=coordinator.tenant_id).first()
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")

    employee = db.query(models.Employee).filter_by(id=member.user_id, tenant_id=coordinator.tenant_id).first()
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")

    membership = models.WorkspaceMember(workspace_id=workspace.id, user_id=employee.id, added_by=coordinator.id)
    try:
        db.add(membership)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if isinstance(error.orig, UniqueViolation):
            raise HTTPException(status_code=409, detail="Employee is already a member of this workspace") from None
        raise HTTPException(status_code=409, detail="Could not add employee to this workspace") from None

    db.refresh(membership)
    return membership
