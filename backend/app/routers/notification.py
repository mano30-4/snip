from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from .. import models, oauth2, schemas
from ..database import get_db


router = APIRouter(tags=["notifications"])


@router.get("/notifications", response_model=schemas.NotificationFeed)
def get_notifications(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    notifications = db.query(models.Notification).filter_by(user_id=user.id).order_by(
        models.Notification.created_at.desc(), models.Notification.id.desc(),
    ).all()
    return {"notifications": notifications, "unread_count": sum(item.read_at is None for item in notifications)}


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
def read_all(
    user: models.Employee = Depends(oauth2.get_current_user),
    db: Session = Depends(get_db),
):
    db.query(models.Notification).filter_by(user_id=user.id, read_at=None).update({
        models.Notification.read_at: datetime.now(UTC),
    })
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
