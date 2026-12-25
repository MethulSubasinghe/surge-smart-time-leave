from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.integrations.models import ActivityLog, DiscardedEventCount, SyncState, WebhookDelivery


class IntegrationsRepository:
    """Data-access layer strictly scoped to integrations-owned tables."""

    def delivery_exists(self, db: Session, *, source: str, delivery_id: str) -> bool:
        return (
            db.scalar(
                select(WebhookDelivery.id).where(
                    WebhookDelivery.source == source, WebhookDelivery.delivery_id == delivery_id
                )
            )
            is not None
        )

    def add_delivery(self, db: Session, *, source: str, delivery_id: str, outcome: str) -> None:
        db.add(WebhookDelivery(source=source, delivery_id=delivery_id, outcome=outcome))

    def activity_exists(self, db: Session, *, external_event_id: str) -> bool:
        return (
            db.scalar(
                select(ActivityLog.id).where(ActivityLog.external_event_id == external_event_id)
            )
            is not None
        )

    def get_activity_by_external_id(self, db: Session, *, external_event_id: str) -> ActivityLog | None:
        return db.scalar(select(ActivityLog).where(ActivityLog.external_event_id == external_event_id))

    def add_activity(self, db: Session, row: ActivityLog) -> None:
        db.add(row)
        db.flush()  # sessions do not autoflush: later lookups in the same delivery must see it

    def get_activity(self, db: Session, activity_id: str) -> ActivityLog | None:
        return db.scalar(select(ActivityLog).where(ActivityLog.id == activity_id))

    def list_user_activity(
        self, db: Session, *, user_id: str, start: datetime, end: datetime
    ) -> list[ActivityLog]:
        """Rows with start <= occurred_at < end (both UTC)."""
        stmt = (
            select(ActivityLog)
            .where(
                ActivityLog.user_id == user_id,
                ActivityLog.occurred_at >= start,
                ActivityLog.occurred_at < end,
            )
            .order_by(ActivityLog.occurred_at.asc())
        )
        return list(db.scalars(stmt).all())

    def list_discarded(self, db: Session, *, since: date) -> list[DiscardedEventCount]:
        stmt = (
            select(DiscardedEventCount)
            .where(DiscardedEventCount.day >= since)
            .order_by(DiscardedEventCount.day.desc(), DiscardedEventCount.source.asc())
        )
        return list(db.scalars(stmt).all())

    def get_sync_state(self, db: Session, *, user_id: str, source: str) -> SyncState | None:
        return db.get(SyncState, (user_id, source))

    def add_sync_state(self, db: Session, row: SyncState) -> None:
        db.add(row)

    def last_import_at(self, db: Session, *, user_id: str, source: str) -> datetime | None:
        return db.scalar(
            select(func.max(ActivityLog.created_at)).where(
                ActivityLog.user_id == user_id, ActivityLog.source == source
            )
        )

    def has_demo_activity(self, db: Session, *, user_id: str, source: str) -> bool:
        # Same marker as EvidenceOut.is_demo.
        return (
            db.scalar(
                select(ActivityLog.id).where(
                    ActivityLog.user_id == user_id,
                    ActivityLog.source == source,
                    ActivityLog.external_event_id.contains(":demo-"),
                ).limit(1)
            )
            is not None
        )

    def increment_discarded(self, db: Session, *, day: date, source: str) -> None:
        # shortcut: read-then-write can lose a count under concurrent deliveries; use an upsert on Postgres if that matters
        row = db.get(DiscardedEventCount, (day, source))
        if row is None:
            row = DiscardedEventCount(day=day, source=source, count=0)
            db.add(row)
        row.count += 1
        db.flush()


integrations_repo = IntegrationsRepository()
