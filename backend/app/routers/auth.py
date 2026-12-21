import os
import secrets
from datetime import UTC, datetime, timedelta

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from httpx2 import HTTPError
from joserfc.errors import JoseError
from passlib.exc import PasswordTruncateError
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas, utils
from ..database import SessionLocal, get_db
from ..frontend import frontend_page


router = APIRouter(tags=["authentication"])
OTP_EXPIRE_MINUTES = 10
OTP_MAX_FAILED_ATTEMPTS = 5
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
        detail="Email or password is incorrect"
    )


def verify_credentials(
    user_credentials: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    try:
        credentials = schemas.UserLogin(
            email=user_credentials.username,
            password=user_credentials.password,
        )
    except ValidationError:
        raise invalid_login()

    user = db.scalar(employee_by_email(credentials.email))
    password_hash = user.password_hash if user is not None else utils.DUMMY_PASSWORD_HASH
    try:
        password_matches = utils.verify(credentials.password, password_hash)
    except ValueError:
        raise invalid_login()

    if user is None or not password_matches:
        raise invalid_login()

    return user


def create_login_token(user: models.Employee):
    if user.status == schemas.UserStatus.DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    if user.status == schemas.UserStatus.INACTIVE:
        if user.temporary_password_expires_at is None:
            raise oauth2.credentials_exception()

        expires_at = utils.as_utc(user.temporary_password_expires_at)
        if expires_at <= datetime.now(UTC):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Temporary password has expired")

        token = oauth2.create_access_token(user.id, user.token_version, temporary_password_expires_at=expires_at)
        return schemas.Token(access_token=token, password_change_required=True)

    token = oauth2.create_access_token(user.id, user.token_version)
    user.last_sign_in_time = datetime.now(UTC)
    return schemas.Token(access_token=token)


@router.post("/login", response_model=schemas.Token)
def login(user: models.Employee = Depends(verify_credentials), db: Session = Depends(get_db)):
    if user.role == schemas.RoleName.ADMIN:
        raise invalid_login()

    token = create_login_token(user)
    if not token.password_change_required:
        db.commit()
    return token


@router.post("/admin/login", response_model=schemas.Token)
def admin_login(user: models.Employee = Depends(verify_credentials), db: Session = Depends(get_db)):
    if user.role != schemas.RoleName.ADMIN:
        raise invalid_login()

    token = create_login_token(user)
    if not token.password_change_required:
        db.commit()
    return token


def can_use_alternate_login(user: models.Employee):
    return user.status == schemas.UserStatus.ACTIVE and user.role != schemas.RoleName.ADMIN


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
    user: models.Employee = Depends(oauth2.get_current_user),
    google=Depends(get_google_client),
):
    if not can_use_alternate_login(user):
        raise HTTPException(status_code=403, detail="Only active employees can link a Google account")

    state = "link-" + secrets.token_urlsafe(24)
    redirect_uri = GOOGLE_REDIRECT_URI or str(request.url_for("google_callback"))
    redirect = await google.authorize_redirect(request, redirect_uri, state=state, login_hint=user.email)
    request.session["google_link"] = {
        "state": state,
        "employee_id": user.id,
        "token_version": user.token_version,
    }
    return {"authorization_url": redirect.headers["location"]}


async def verify_google_login(request: Request):
    if "text/html" in request.headers.get("accept", ""):
        return None

    google = get_google_client()
    try:
        token = await google.authorize_access_token(request)
    except (OAuthError, JoseError):
        raise HTTPException(status_code=401, detail="Could not verify Google sign-in") from None
    except HTTPError:
        raise HTTPException(status_code=502, detail="Could not reach Google") from None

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
        user = db.query(models.Employee).filter_by(google_sub=google_sub).first()
    else:
        user = db.get(models.Employee, link["employee_id"], with_for_update=True)
        if user is None or user.token_version != link["token_version"]:
            raise oauth2.credentials_exception()

    if user is None or not can_use_alternate_login(user):
        raise HTTPException(status_code=403, detail="Google sign-in requires an active linked employee account")
    if user.email != identity["email"].lower():
        raise HTTPException(status_code=403, detail="Use the Google account for your work email")

    if link is not None:
        if user.google_sub is not None and user.google_sub != google_sub:
            raise HTTPException(status_code=409, detail="This employee already has a linked Google account")
        user.google_sub = google_sub

    token = create_login_token(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This Google account is already linked") from None

    return JSONResponse(token.model_dump(), headers={"Cache-Control": "no-store"})


def invalid_otp(too_many_attempts: bool = False):
    detail = "Invalid or expired sign-in code"
    if too_many_attempts:
        detail = "Too many incorrect codes. Request a new code from the login screen."
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def issue_login_otp(email: str):
    with SessionLocal() as db:
        user = db.scalar(employee_by_email(email).with_for_update())
        if user is None or not can_use_alternate_login(user):
            return

        otp = db.query(models.EmployeeOTP).filter_by(employee_id=user.id).first()
        if otp is None:
            otp = models.EmployeeOTP(employee_id=user.id, failed_attempts=0)
            db.add(otp)
        elif otp.used or utils.as_utc(otp.expires_at) <= datetime.now(UTC):
            otp.failed_attempts = 0

        code = utils.generate_login_otp()
        while otp.otp_hash and utils.verify(code, otp.otp_hash):
            code = utils.generate_login_otp()

        otp.otp_hash = utils.hash(code)
        otp.expires_at = datetime.now(UTC) + timedelta(minutes=OTP_EXPIRE_MINUTES)
        otp.used = False
        recipient = user.email
        db.commit()

    utils.send_login_otp(recipient, code)


@router.post("/login/otp", status_code=status.HTTP_202_ACCEPTED)
async def request_otp(credentials: schemas.OTPRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(issue_login_otp, credentials.email)
    return {"message": "If the account is eligible, we'll send a code."}


@router.post("/login/otp/verify", response_model=schemas.Token)
def verify_otp(credentials: schemas.OTPVerify, db: Session = Depends(get_db)):
    user = db.scalar(employee_by_email(credentials.email).with_for_update())
    if user is None or not can_use_alternate_login(user):
        raise invalid_otp()

    otp = db.query(models.EmployeeOTP).filter_by(employee_id=user.id).first()
    if otp is None or utils.as_utc(otp.expires_at) <= datetime.now(UTC):
        raise invalid_otp()
    if otp.used or otp.otp_hash is None:
        raise invalid_otp(otp.failed_attempts > OTP_MAX_FAILED_ATTEMPTS)

    if not utils.verify(credentials.code, otp.otp_hash):
        otp.failed_attempts += 1
        too_many_attempts = otp.failed_attempts > OTP_MAX_FAILED_ATTEMPTS
        if too_many_attempts:
            otp.used = True
            otp.otp_hash = None
        db.commit()
        raise invalid_otp(too_many_attempts)

    otp.used = True
    otp.otp_hash = None
    token = create_login_token(user)
    db.commit()
    return token


@router.post("/change_password", response_model=schemas.Token, responses={204: {"description": "Password reset"}})
def change_password(
    password: schemas.ChangePassword,
    user: models.Employee = Depends(oauth2.get_password_change_user), db: Session = Depends(get_db),
):
    try:
        password_hash = utils.hash(password.new_password)
    except PasswordTruncateError:
        raise HTTPException(status_code=422, detail="Choose a different password") from None

    if utils.verify(password.new_password, user.password_hash):
        raise HTTPException(status_code=422, detail="Choose a different password")

    now = datetime.now(UTC)
    first_login = user.status == schemas.UserStatus.INACTIVE
    if first_login and utils.as_utc(user.temporary_password_expires_at) <= now:
        raise oauth2.credentials_exception()

    user.password_hash = password_hash
    user.token_version += 1
    user.password_reset_id = None
    if not first_login:
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    user.status = schemas.UserStatus.ACTIVE
    user.temporary_password_expires_at = None
    user.last_sign_in_time = now
    token = oauth2.create_access_token(user.id, user.token_version)
    db.commit()
    return schemas.Token(access_token=token)
