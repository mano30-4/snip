from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas, utils
from ..database import commit_or_conflict, first_or_404, get_db


router = APIRouter(tags=["workspaces"])


def workspaces_for_user(current_user: models.Employee, db: Session):
    oauth2.check_role(current_user.role, oauth2.WORKSPACE_ROLES, "Workspace access is required")
    workspace_query = db.query(models.Workspace).filter_by(tenant_id=current_user.tenant_id)
    if current_user.role == schemas.RoleName.MEMBER:
        return workspace_query.join(models.WorkspaceMember).filter(models.WorkspaceMember.user_id == current_user.id)
    return workspace_query


@router.get("/workspaces", response_model=list[schemas.WorkspaceOut])
def get_workspaces(
    current_user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    return (workspaces_for_user(current_user, db)
            .order_by(models.Workspace.name, models.Workspace.id).all())


@router.get("/workspaces/{workspace_id}/links", response_model=list[schemas.LinkListItem])
def get_workspace_links(
    workspace_id: int,
    current_user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    workspace = first_or_404(
        workspaces_for_user(current_user, db).filter(models.Workspace.id == workspace_id),
        "Workspace not found",
    )

    links = (
        db.query(models.Link, models.Employee.name)
        .join(models.Employee, models.Link.created_by == models.Employee.id)
        .filter(models.Link.workspace_id == workspace.id, models.Link.trashed_at.is_(None))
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
    workspace_data: schemas.WorkspaceCreate,
    current_user: models.Employee = Depends(oauth2.require_roles(
        schemas.RoleName.ADMIN, schemas.RoleName.COORDINATOR,
        detail="Admin or coordinator access is required",
    )),
    db: Session = Depends(get_db),
):
    workspace = models.Workspace(
        name=workspace_data.name.strip(),
        tenant_id=current_user.tenant_id,
        created_by=current_user.id,
    )
    db.add(workspace)
    db.commit()
    db.refresh(workspace)
    return workspace


@router.post("/workspace/add_member", status_code=status.HTTP_201_CREATED, response_model=schemas.WorkspaceMemberOut)
def add_workspace_member(
    member_data: schemas.WorkspaceMemberCreate,
    current_user: models.Employee = Depends(oauth2.require_roles(
        schemas.RoleName.COORDINATOR,
        detail="Coordinator access is required",
    )),
    db: Session = Depends(get_db),
):
    workspace = first_or_404(
        db.query(models.Workspace).filter_by(id=member_data.workspace_id, tenant_id=current_user.tenant_id),
        "Workspace not found",
    )
    employee = first_or_404(
        db.query(models.Employee).filter_by(id=member_data.user_id, tenant_id=current_user.tenant_id),
        "Employee not found",
    )

    membership = models.WorkspaceMember(workspace_id=workspace.id, user_id=employee.id, added_by=current_user.id)
    db.add(membership)
    commit_or_conflict(
        db, "Could not add employee to this workspace",
        duplicate_detail="Employee is already a member of this workspace",
    )

    db.refresh(membership)
    return membership
