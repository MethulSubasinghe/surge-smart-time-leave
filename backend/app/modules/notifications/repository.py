from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.notifications.models import Notification


class NotificationRepository:
    """Data-access layer strictly scoped to notifications-owned tables."""

    def get(self, db: Session, notification_id: str) -> Notification | None:
        return db.get(Notification, notification_id)

    def exists(self, db: Session, *, event: str, recipient_user_id: str, ref_id: str) -> bool:
        stmt = select(Notification.id).where(
            Notification.event == event,
            Notification.recipient_user_id == recipient_user_id,
            Notification.ref_id == ref_id,
        )
        return db.scalar(stmt) is not None

    def list_for_user(self, db: Session, *, user_id: str, limit: int = 100) -> list[Notification]:
        stmt = (
            select(Notification)
            .where(Notification.recipient_user_id == user_id)
            .order_by(Notification.created_at.desc())
            .limit(limit)
        )
        return list(db.scalars(stmt).all())

    def add(self, db: Session, row: Notification) -> None:
        db.add(row)


notification_repo = NotificationRepository()
