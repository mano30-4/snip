import os
import secrets
from datetime import UTC, datetime, timedelta

import ulid
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from httpx2 import HTTPError
from joserfc.errors import JoseError
from passlib.exc import PasswordTruncateError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas, utils
from ..database import SessionLocal, commit_or_conflict, get_db
from ..frontend import frontend_page
from ..queueing import publish_event


router = APIRouter(tags=["authentication"])
OTP_EXPIRE_MINUTES = 10
OTP_MAX_FAILED_ATTEMPTS = 5
INVALID_LOGIN_DETAIL = "Email or password is incorrect"
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "")

google_oauth = OAuth()
google_client_id = os.getenv("GOOGLE_CLIENT_ID")
google_client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
if google_client_id and google_client_secret:
    google_oauth.register(
        "google",
        client_id=google_client_id,
        client_secret=google_client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email", "code_challenge_method": "S256"},
    )


def employee_by_email(email: str):
    return select(models.Employee).where(models.Employee.email == email.lower())


def invalid_login():
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=INVALID_LOGIN_DETAIL,
    )


def verify_credentials(
    credentials_form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    try:
        credentials = schemas.UserLogin(
            email=credentials_form.username,
            password=credentials_form.password,
        )
        employee = db.scalar(employee_by_email(credentials.email))
        password_hash = employee.password_hash if employee is not None else utils.DUMMY_PASSWORD_HASH
        password_matches = utils.verify(credentials.password, password_hash)
    except ValueError:
        raise invalid_login()

    if employee is None or not password_matches:
        raise invalid_login()

    return employee


def validate_temporary_password(employee: models.Employee, now: datetime, expired_error: HTTPException):
    if employee.temporary_password_expires_at is None:
        raise oauth2.credentials_exception()

    expires_at = utils.as_utc(employee.temporary_password_expires_at)
    if expires_at <= now:
        raise expired_error
    return expires_at


def create_login_token(employee: models.Employee):
    if employee.status == schemas.UserStatus.DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    now = datetime.now(UTC)
    first_login = employee.status == schemas.UserStatus.INACTIVE
    expires_at = None
    if first_login:
        expires_at = validate_temporary_password(
            employee, now,
            HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Temporary password has expired"),
        )
    else:
        employee.last_sign_in_time = now

    return schemas.Token(
        access_token=oauth2.create_access_token(employee.id, employee.token_version, expires_at),
        password_change_required=first_login,
    )


def login_with_roles(employee: models.Employee, db: Session, allowed_roles: tuple[schemas.RoleName, ...]):
    oauth2.check_role(employee.role, allowed_roles, INVALID_LOGIN_DETAIL, status.HTTP_401_UNAUTHORIZED)
    token = create_login_token(employee)
    if not token.password_change_required:
        db.commit()
    return token


@router.post("/login", response_model=schemas.Token)
def login(employee: models.Employee = Depends(verify_credentials), db: Session = Depends(get_db)):
    return login_with_roles(employee, db, oauth2.NON_ADMIN_ROLES)


@router.post("/admin/login", response_model=schemas.Token)
def admin_login(employee: models.Employee = Depends(verify_credentials), db: Session = Depends(get_db)):
    return login_with_roles(employee, db, (schemas.RoleName.ADMIN,))


def can_use_alternate_login(employee: models.Employee | None):
    return (
        employee is not None
        and employee.status == schemas.UserStatus.ACTIVE
        and employee.role in oauth2.NON_ADMIN_ROLES
    )


def get_google_client():
    google = google_oauth.create_client("google")
    if google is None:
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")
    return google


@router.get("/login/google")
async def login_google(request: Request, authorization_url: bool = False, google=Depends(get_google_client)):
    redirect_uri = GOOGLE_REDIRECT_URI or str(request.url_for("google_callback"))
    redirect = await google.authorize_redirect(request, redirect_uri)
    if authorization_url:
        return {"authorization_url": redirect.headers["location"]}
    return redirect


@router.post("/auth/google/link")
async def link_google(
    request: Request,
    current_user: models.Employee = Depends(oauth2.require_roles(
        *oauth2.NON_ADMIN_ROLES,
        detail="Only active employees can link a Google account",
    )),
    google=Depends(get_google_client),
):
    state = "link-" + secrets.token_urlsafe(24)
    redirect_uri = GOOGLE_REDIRECT_URI or str(request.url_for("google_callback"))
    redirect = await google.authorize_redirect(request, redirect_uri, state=state, login_hint=current_user.email)
    request.session["google_link"] = {
        "state": state,
        "employee_id": current_user.id,
        "token_version": current_user.token_version,
    }
    return {"authorization_url": redirect.headers["location"]}


async def verify_google_login(request: Request):
    if "text/html" in request.headers.get("accept", ""):
        return None

    google = get_google_client()
    try:
        token = await google.authorize_access_token(request)
    except (OAuthError, JoseError):
        raise HTTPException(status_code=401, detail="Could not verify Google sign-in")
    except HTTPError:
        raise HTTPException(status_code=502, detail="Could not reach Google")

    identity = token.get("userinfo") or {}
    if not identity.get("sub") or not identity.get("email") or identity.get("email_verified") is not True:
        raise HTTPException(status_code=401, detail="Google sign-in requires a verified email")

    link = None
    state = request.query_params.get("state", "")
    if state.startswith("link-"):
        link = request.session.get("google_link")
        if link is None or link["state"] != state:
            raise HTTPException(status_code=401, detail="Google linking request expired")
        request.session.pop("google_link")

    return identity, link


@router.get("/auth/callback", response_model=schemas.Token)
def google_callback(google_login=Depends(verify_google_login), db: Session = Depends(get_db)):
    if google_login is None:
        return frontend_page()

    identity, link = google_login
    google_sub = identity["sub"]

    if link is None:
        employee = db.query(models.Employee).filter_by(google_sub=google_sub).first()
    else:
        employee = oauth2.get_verified_employee(link["employee_id"], link["token_version"], db, lock_user=True)

    if not can_use_alternate_login(employee):
        raise HTTPException(status_code=403, detail="Google sign-in requires an active linked employee account")
    if employee.email != identity["email"].lower():
        raise HTTPException(status_code=403, detail="Use the Google account for your work email")

    if link is not None:
        if employee.google_sub is not None and employee.google_sub != google_sub:
            raise HTTPException(status_code=409, detail="This employee already has a linked Google account")
        employee.google_sub = google_sub

    token = create_login_token(employee)
    commit_or_conflict(db, "This Google account is already linked")

    return JSONResponse(token.model_dump(), headers={"Cache-Control": "no-store"})


def invalid_otp(too_many_attempts: bool = False):
    detail = ("Too many incorrect codes. Request a new code from the login screen."
              if too_many_attempts else "Invalid or expired sign-in code")
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def otp_is_expired(otp: models.EmployeeOTP | None):
    return otp is None or otp.expires_at is None or utils.as_utc(otp.expires_at) <= datetime.now(UTC)


def otp_attempts_exceeded(otp: models.EmployeeOTP):
    return otp.failed_attempts > OTP_MAX_FAILED_ATTEMPTS


def issue_login_otp(email: str):
    with SessionLocal() as db:
        employee = db.scalar(employee_by_email(email).with_for_update())
        if not can_use_alternate_login(employee):
            return

        otp = db.query(models.EmployeeOTP).filter_by(employee_id=employee.id).first()
        if otp is None:
            otp = models.EmployeeOTP(employee_id=employee.id, failed_attempts=0)
            db.add(otp)
        elif otp.used or otp_is_expired(otp):
            otp.failed_attempts = 0

        code = utils.generate_login_otp()
        while otp.otp_hash and utils.verify(code, otp.otp_hash):
            code = utils.generate_login_otp()

        otp.otp_hash = utils.hash(code)
        otp.expires_at = datetime.now(UTC) + timedelta(minutes=OTP_EXPIRE_MINUTES)
        otp.used = False
        event = {
            "event_id": str(ulid.new()),
            "type": "otp.requested",
            "company_id": employee.tenant_id,
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {
                "recipient_id": employee.id, "recipient_email": employee.email,
                "code": code, "expires_at": otp.expires_at.isoformat(),
            },
        }
        db.commit()

    publish_event(event, priority=9)


@router.post("/login/otp", status_code=status.HTTP_202_ACCEPTED)
async def request_otp(credentials: schemas.OTPRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(issue_login_otp, credentials.email)
    return {"message": "If the account is eligible, we'll send a code."}


@router.post("/login/otp/verify", response_model=schemas.Token)
def verify_otp(credentials: schemas.OTPVerify, db: Session = Depends(get_db)):
    employee = db.scalar(employee_by_email(credentials.email).with_for_update())
    if not can_use_alternate_login(employee):
        raise invalid_otp()

    otp = db.query(models.EmployeeOTP).filter_by(employee_id=employee.id).first()
    if otp_is_expired(otp):
        raise invalid_otp()
    if otp.used or otp.otp_hash is None:
        raise invalid_otp(otp_attempts_exceeded(otp))

    if not utils.verify(credentials.code, otp.otp_hash):
        otp.failed_attempts += 1
        too_many_attempts = otp_attempts_exceeded(otp)
        if too_many_attempts:
            otp.used = True
            otp.otp_hash = None
        db.commit()
        raise invalid_otp(too_many_attempts)

    otp.used = True
    otp.otp_hash = None
    token = create_login_token(employee)
    db.commit()
    return token


@router.post("/change_password", response_model=schemas.Token, responses={204: {"description": "Password reset"}})
def change_password(
    password: schemas.ChangePassword,
    current_user: models.Employee = Depends(oauth2.get_password_change_user),
    db: Session = Depends(get_db),
):
    try:
        password_hash = utils.hash(password.new_password)
    except PasswordTruncateError:
        raise HTTPException(status_code=422, detail="Choose a different password")

    if utils.verify(password.new_password, current_user.password_hash):
        raise HTTPException(status_code=422, detail="Choose a different password")

    now = datetime.now(UTC)
    first_login = current_user.status == schemas.UserStatus.INACTIVE

    if first_login:
        validate_temporary_password(current_user, now, oauth2.credentials_exception())

    current_user.password_hash = password_hash
    current_user.token_version += 1
    current_user.password_reset_id = None

    response = Response(status_code=204)

    if first_login:
        current_user.status = schemas.UserStatus.ACTIVE
        current_user.temporary_password_expires_at = None
        current_user.last_sign_in_time = now
        response = schemas.Token(
            access_token=oauth2.create_access_token(
                current_user.id, current_user.token_version
            )
        )

    db.commit()
    return response
