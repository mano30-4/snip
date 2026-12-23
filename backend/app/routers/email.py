from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pika.exceptions import AMQPError
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas
from ..database import first_or_404, get_db
from ..queueing import EMAIL_QUEUE, get_publish_channel, publish_event, publish_message


router = APIRouter(tags=["emails"])


def email_logs_for_admin(user, db):
    return db.query(models.EmailLog).join(
        models.Employee, models.Employee.email == models.EmailLog.recipient,
    ).filter(models.Employee.tenant_id == user.tenant_id)


@router.get("/admin/emails", response_model=list[schemas.EmailLogOut])
def get_emails(
    user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    return email_logs_for_admin(user, db).order_by(models.EmailLog.id.desc()).all()


def queue_email_retry(log, db):
    if log.status != "failed" or not log.event_payload:
        raise HTTPException(status_code=409, detail="Only failed emails can be retried")

    try:
        if log.attempt == 0 and log.template == "user.invited":
            publish_event(log.event_payload, priority=log.priority)
        else:
            publish_message(
                get_publish_channel(), "", EMAIL_QUEUE, log.event_payload,
                headers={"attempt": 0}, priority=log.priority,
            )
    except (AMQPError, OSError):
        db.rollback()
        raise HTTPException(status_code=503, detail="Email queue is unavailable")

    log.status = "retrying"
    log.attempt = 0
    log.next_try_at = datetime.now(UTC)
    db.commit()


@router.post("/admin/emails/{email_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry_failed_email(
    email_id: int,
    user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    log = first_or_404(
        email_logs_for_admin(user, db).filter(models.EmailLog.id == email_id).with_for_update(of=models.EmailLog),
        "Email not found",
    )
    queue_email_retry(log, db)
    return {"message": "Email queued for retry"}


@router.post("/admin/emails/retry-failed", status_code=status.HTTP_202_ACCEPTED)
def retry_all_failed_emails(
    user: models.Employee = Depends(oauth2.get_admin_user),
    db: Session = Depends(get_db),
):
    failed = email_logs_for_admin(user, db).filter(
        models.EmailLog.status == "failed", models.EmailLog.event_payload.is_not(None),
    )
    email_ids = [row.id for row in failed.with_entities(models.EmailLog.id).all()]
    queued = 0
    for email_id in email_ids:
        log = failed.filter(models.EmailLog.id == email_id).with_for_update(of=models.EmailLog).first()
        if log is not None:
            queue_email_retry(log, db)
            queued += 1
    return {"queued": queued}
