import logging
import os
import secrets
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from passlib.context import CryptContext


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__truncate_error=True)
TEMPORARY_PASSWORD_HOURS = 48
logger = logging.getLogger(__name__)


def hash(password: str):
    return pwd_context.hash(password)


def verify(plain_password: str, hashed_password: str):
    return pwd_context.verify(plain_password, hashed_password)


DUMMY_PASSWORD_HASH = hash(secrets.token_urlsafe(18))


def generate_login_otp():
    return f"{secrets.randbelow(1_000_000):06d}"


def deliver_mailpit_email(email: str, subject: str, body: str, event_id: str | None = None):
    message = EmailMessage()
    message["From"] = "no-reply@snip.local"
    message["To"] = email
    message["Subject"] = subject
    if event_id:
        message["Message-ID"] = f"<{event_id}@snip.local>"
    message.set_content(body)

    with smtplib.SMTP("127.0.0.1", 1025, timeout=10) as smtp:
        smtp.send_message(message)


def send_mailpit_email(email: str, subject: str, body: str):
    try:
        deliver_mailpit_email(email, subject, body)
    except (OSError, smtplib.SMTPException):
        logger.warning("Could not deliver a Snip email")


def send_login_otp(email: str, code: str):
    send_mailpit_email(
        email, "Your Snip sign-in code", f"Your sign-in code is {code}. It expires in 10 minutes.",
    )


def send_password_reset_link(email: str, token: str, reset_page: str):
    reset_page = os.getenv("SNIP_PASSWORD_RESET_URL") or reset_page
    link = f"{reset_page}#token={token}"
    body = (
        f"Your admin requested a password reset. This link expires in 15 minutes.\n\n{link}\n\n"
        "Open the link in your browser to choose a new password."
    )
    send_mailpit_email(email, "Reset your Snip password", body)


def generate_temporary_password():
    password = secrets.token_urlsafe(18)
    expires_at = datetime.now(UTC) + timedelta(hours=TEMPORARY_PASSWORD_HOURS)
    return password, expires_at


def as_utc(timestamp: datetime):
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(UTC)
