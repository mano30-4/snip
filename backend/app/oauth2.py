import os
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from . import models, schemas
from .database import get_db


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/login", scheme_name="EmployeeLogin")
admin_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/admin/login", scheme_name="AdminLogin")

SECRET_KEY = os.getenv("SNIP_SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
PASSWORD_CHANGE_EXPIRE_MINUTES = 10
PASSWORD_RESET_EXPIRE_MINUTES = 15
NON_ADMIN_ROLES = (schemas.RoleName.COORDINATOR, schemas.RoleName.MEMBER, schemas.RoleName.VIEWER)
WORKSPACE_ROLES = (schemas.RoleName.ADMIN, schemas.RoleName.COORDINATOR, schemas.RoleName.MEMBER)


def create_access_token(user_id: int, token_version: int, temporary_password_expires_at: datetime | None = None):
    purpose = "access"
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    if temporary_password_expires_at is not None:
        purpose = "change_password"
        expires_at = min(temporary_password_expires_at, now + timedelta(minutes=PASSWORD_CHANGE_EXPIRE_MINUTES))

    data = {"sub": str(user_id), "token_version": token_version, "purpose": purpose, "exp": expires_at}
    return jwt.encode(data, SECRET_KEY, algorithm=ALGORITHM)


def create_password_reset_token(user_id: int, token_version: int):
    reset_id = secrets.token_urlsafe(16)
    data = {
        "sub": str(user_id),
        "token_version": token_version,
        "purpose": "password_reset",
        "jti": reset_id,
        "exp": datetime.now(UTC) + timedelta(minutes=PASSWORD_RESET_EXPIRE_MINUTES),
    }
    return jwt.encode(data, SECRET_KEY, algorithm=ALGORITHM), reset_id


def credentials_exception():
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def check_role(
    role: schemas.RoleName,
    allowed_roles: tuple[schemas.RoleName, ...],
    detail: str,
    status_code: int = status.HTTP_403_FORBIDDEN,
):
    if role not in allowed_roles:
        raise HTTPException(status_code=status_code, detail=detail)


def get_verified_employee(user_id: int, token_version: int, db: Session, lock_user: bool = False):
    employee = db.get(models.Employee, user_id, with_for_update=lock_user)
    if employee is None or employee.token_version != token_version:
        raise credentials_exception()
    return employee


def get_token_context(token: str, purposes: tuple[str, ...], db: Session, lock_user: bool = False):
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM],
            options={"require": ["sub", "exp", "purpose", "token_version"]},
        )
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise credentials_exception()

    if payload["purpose"] not in purposes:
        raise credentials_exception()

    employee = get_verified_employee(user_id, payload["token_version"], db, lock_user=lock_user)
    return employee, payload


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    current_user, _ = get_token_context(token, ("access",), db)
    if current_user.status != schemas.UserStatus.ACTIVE:
        raise credentials_exception()
    return current_user


def require_roles(
    *roles: schemas.RoleName,
    detail: str = "Access is forbidden for this role",
    token_scheme: OAuth2PasswordBearer = oauth2_scheme,
):
    def get_user_with_role(token: str = Depends(token_scheme), db: Session = Depends(get_db)):
        current_user = get_current_user(token, db)
        check_role(current_user.role, roles, detail)
        return current_user

    return get_user_with_role


get_admin_user = require_roles(
    schemas.RoleName.ADMIN,
    detail="Admin access is required",
    token_scheme=admin_oauth2_scheme,
)


def get_password_change_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    current_user, payload = get_token_context(token, ("change_password", "password_reset"), db, lock_user=True)

    if payload["purpose"] == "change_password":
        if current_user.status != schemas.UserStatus.INACTIVE or current_user.temporary_password_expires_at is None:
            raise credentials_exception()
    elif (
        current_user.status != schemas.UserStatus.ACTIVE
        or current_user.role == schemas.RoleName.ADMIN
        or current_user.password_reset_id is None
        or current_user.password_reset_id != payload.get("jti")
    ):
        raise credentials_exception()

    return current_user
