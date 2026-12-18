from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user
from app.modules.notifications.schemas import NotificationOut
from app.modules.notifications.service import notification_service

router = APIRouter(tags=["Notifications"])


@router.get("/api/notifications", response_model=list[NotificationOut])
def list_my_notifications(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return notification_service.list_mine(db, actor.id)


@router.post("/api/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(
    notification_id: str, actor: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return notification_service.mark_read(db, actor.id, notification_id)
