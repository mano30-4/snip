import argparse
import json
import smtplib
from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.postgresql import insert

from . import models, schemas, utils
from .database import SessionLocal
from .queueing import (
    AUDIT_QUEUE, EMAIL_DLQ, EMAIL_QUEUE, EMAIL_RETRIES, NOTIFY_QUEUE,
    SECURITY_EMAIL_TYPES, connect, declare_queues, publish_message,
)


def claim_event(db, consumer, event_id):
    statement = insert(models.ProcessedEvent).values(
        consumer=consumer, event_id=event_id,
    ).on_conflict_do_nothing().returning(models.ProcessedEvent.event_id)
    return db.scalar(statement) is not None


def event_content(event):
    payload = event["payload"]
    if event["type"] == "link.shared":
        end_date = datetime.fromisoformat(payload["end_date"]).strftime("%d %b %Y")
        return "Link shared with you", f'{payload["sender_name"]} shared /s/{payload["short_url"]} with you until {end_date}.'
    if event["type"] == "report.ready":
        return "Report ready", f'Your {payload["format"].upper()} report for {payload["start_date"]} to {payload["end_date"]} is ready.'
    if event["type"] == "user.invited":
        return "Welcome to Snip", f'Hi {payload["recipient_name"]}, your account has been created. Use the temporary password provided by your admin.'
    if event["type"] == "otp.requested":
        return "Your Snip sign-in code", f'Your sign-in code is {payload["code"]}. It expires 10 minutes after your request.'
    if event["type"] == "password.reset_requested":
        return "Reset your Snip password", "Open the link below to choose a new password. This link expires 15 minutes after your request."
    raise ValueError(f'Unsupported event: {event["type"]}')


def save_notification(event):
    title, body = event_content(event)
    payload = event["payload"]
    with SessionLocal.begin() as db:
        if claim_event(db, NOTIFY_QUEUE, event["event_id"]):
            db.add(models.Notification(
                user_id=payload["recipient_id"], event_id=event["event_id"], event_type=event["type"],
                title=title, body=body, link=payload["link"],
            ))


def save_audit(event):
    payload = event["payload"]
    if event["type"] == "link.shared":
        target = f'link:{payload["link_id"]}'
        details = {"link_id": payload["link_id"], "viewer_id": payload["recipient_id"], "end_date": payload["end_date"]}
    elif event["type"] in ("user.invited", "password.reset_requested"):
        target = f'user:{payload["recipient_id"]}'
        details = {"user_id": payload["recipient_id"]}
    else:
        raise ValueError(f'Unsupported audit event: {event["type"]}')

    with SessionLocal.begin() as db:
        if claim_event(db, AUDIT_QUEUE, event["event_id"]):
            db.add(models.AuditLog(
                event_id=event["event_id"], tenant_id=event["company_id"], actor_id=payload["actor_id"],
                event_type=event["type"], target=target, details=details,
            ))


def get_email_log(event, priority, db):
    db.execute(insert(models.EmailLog).values(
        event_id=event["event_id"], recipient=event["payload"]["recipient_email"],
        template=event["type"], priority=priority, attempt=0, status="retrying",
    ).on_conflict_do_nothing(index_elements=[models.EmailLog.event_id]))
    return db.query(models.EmailLog).filter_by(event_id=event["event_id"]).with_for_update().one()


def security_email_valid(event, db):
    if event["type"] not in SECURITY_EMAIL_TYPES:
        return True

    payload = event["payload"]
    now = datetime.now(UTC)
    if datetime.fromisoformat(payload["expires_at"]) <= now:
        return False

    employee = db.get(models.Employee, payload["recipient_id"])
    if employee is None or employee.status != schemas.UserStatus.ACTIVE or employee.email != payload["recipient_email"]:
        return False

    if event["type"] == "otp.requested":
        otp = db.query(models.EmployeeOTP).filter_by(employee_id=employee.id).first()
        return bool(
            otp and not otp.used and otp.otp_hash and utils.as_utc(otp.expires_at) > now
            and utils.verify(payload["code"], otp.otp_hash)
        )

    return employee.password_reset_id == payload["reset_id"] and employee.token_version == payload["token_version"]


def send_email(event, priority, attempt):
    title, body = event_content(event)
    payload = event["payload"]
    with SessionLocal.begin() as db:
        log = get_email_log(event, priority, db)
        if log.status in ("sent", "failed") or log.attempt > attempt:
            return
        if not security_email_valid(event, db):
            log.status = "failed"
            log.last_response = "Code or reset link expired or was replaced. Request a new one."
            log.next_try_at = None
            log.event_payload = None
            return
        if not claim_event(db, EMAIL_QUEUE, event["event_id"]):
            return

        link = payload.get("email_link")
        email_body = f"{body}\n\n{link}" if link else body
        utils.deliver_mailpit_email(
            payload["recipient_email"], title, email_body, event["event_id"],
        )
        log.attempt = attempt + 1
        log.status = "sent"
        log.last_response = "250 OK"
        log.sent_at = datetime.now(UTC)
        log.next_try_at = None
        log.event_payload = None


def permanent_smtp_failure(error):
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return bool(error.recipients) and all(code >= 500 for code, _ in error.recipients.values())
    return isinstance(error, smtplib.SMTPResponseException) and error.smtp_code >= 500


def retry_email(channel, event, priority, attempt, error):
    with SessionLocal.begin() as db:
        log = get_email_log(event, priority, db)
        if log.status in ("sent", "failed") or log.attempt > attempt:
            return
        reason = str(error)[:500]
        headers = {"attempt": attempt + 1, "failure_reason": reason}

        log.attempt = attempt + 1
        log.last_response = reason
        security_event = event["type"] in SECURITY_EMAIL_TYPES
        log.event_payload = None if security_event else event
        can_retry = attempt < len(EMAIL_RETRIES) and not permanent_smtp_failure(error)
        if can_retry:
            queue, delay = EMAIL_RETRIES[attempt]
            next_try_at = datetime.now(UTC) + timedelta(milliseconds=delay)
            if security_event and next_try_at >= datetime.fromisoformat(event["payload"]["expires_at"]):
                can_retry = False
                log.last_response = f"{reason}. The credential will expire before the next retry. Request a new one."
                headers["failure_reason"] = log.last_response
        if can_retry:
            publish_message(channel, "", queue, event, headers, priority=priority)
            log.status = "retrying"
            log.next_try_at = next_try_at
        else:
            failed_event = event
            if security_event:
                failed_event = {**event, "payload": {
                    key: value for key, value in event["payload"].items() if key not in ("code", "email_link", "reset_id")
                }}
            publish_message(channel, "", EMAIL_DLQ, failed_event, headers, priority=priority)
            log.status = "failed"
            log.next_try_at = None


def run_worker(queue):
    with connect() as connection:
        channel = connection.channel()
        declare_queues(channel)
        channel.confirm_delivery()
        channel.basic_qos(prefetch_count=1)
        print(f"{queue} worker started", flush=True)

        for delivery, properties, body in channel.consume(queue, auto_ack=False):
            try:
                event = json.loads(body)
                if queue == NOTIFY_QUEUE:
                    save_notification(event)
                elif queue == AUDIT_QUEUE:
                    save_audit(event)
                else:
                    priority = properties.priority or 1
                    attempt = int((properties.headers or {}).get("attempt", 0))
                    try:
                        send_email(event, priority, attempt)
                    except (OSError, smtplib.SMTPException) as error:
                        retry_email(channel, event, priority, attempt, error)
            except (KeyError, ValueError, TypeError) as error:
                print(f"Invalid event: {error}", flush=True)
                channel.basic_reject(delivery_tag=delivery.delivery_tag, requeue=False)
                continue

            channel.basic_ack(delivery_tag=delivery.delivery_tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("queue", choices=[NOTIFY_QUEUE, EMAIL_QUEUE, AUDIT_QUEUE])
    run_worker(parser.parse_args().queue)
