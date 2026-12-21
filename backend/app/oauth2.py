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

SECRET_KEY = os.getenv("SNIP_SECRET_KEY") or secrets.token_urlsafe(32)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
PASSWORD_CHANGE_EXPIRE_MINUTES = 10
PASSWORD_RESET_EXPIRE_MINUTES = 15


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

    user = db.get(models.Employee, user_id, with_for_update=lock_user)
    if user is None or user.token_version != payload["token_version"]:
        raise credentials_exception()
    return user, payload


def get_token_user(token: str, purpose: str, db: Session):
    user, _ = get_token_context(token, (purpose), db)
    return user


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    user = get_token_user(token, "access",db)
    if user.status != schemas.UserStatus.ACTIVE:
        raise credentials_exception()
    return user


def get_admin_user(token: str = Depends(admin_oauth2_scheme), db: Session = Depends(get_db)):
    user = get_current_user(token, db)
    if user.role != schemas.RoleName.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access is required")
    return user


def get_password_change_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    user, payload = get_token_context(token, ("change_password", "password_reset"), db, lock_user=True)

    if payload["purpose"] == "change_password":
        if user.status != schemas.UserStatus.INACTIVE or user.temporary_password_expires_at is None:
            raise credentials_exception()
    elif (
        user.status != schemas.UserStatus.ACTIVE
        or user.role == schemas.RoleName.ADMIN
        or user.password_reset_id is None
        or user.password_reset_id != payload.get("jti")
    ):
        raise credentials_exception()

    return user
