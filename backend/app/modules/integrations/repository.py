from datetime import date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.integrations.models import (
    ActivityLog,
    CalendarConnection,
    CalendarEventLink,
    CalendarLeaveEvent,
    CalendarLeaveSwitch,
    DiscardedEventCount,
    EvidenceSource,
    SyncState,
    WebhookDelivery,
)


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

    def list_meetings_by_prefix(self, db: Session, *, user_id: str, prefix: str) -> list[ActivityLog]:
        rows = db.scalars(select(ActivityLog).where(
            ActivityLog.user_id == user_id,
            ActivityLog.source == EvidenceSource.CALENDAR.value,
            ActivityLog.external_event_id.startswith(prefix, autoescape=True),
        ))
        return [r for r in rows if r.external_event_id.startswith(prefix)]  # LIKE ignores case on SQLite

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

    def delete_sync_state(self, db: Session, *, user_id: str, source: str) -> None:
        db.execute(delete(SyncState).where(SyncState.user_id == user_id, SyncState.source == source))

    def get_calendar_connection(
        self, db: Session, *, user_id: str, for_update: bool = False
    ) -> CalendarConnection | None:
        return db.get(CalendarConnection, user_id, with_for_update=for_update or None, populate_existing=for_update)

    def add_calendar_connection(self, db: Session, row: CalendarConnection) -> None:
        db.add(row)

    def delete_calendar_connection(self, db: Session, row: CalendarConnection) -> None:
        db.delete(row)

    def list_calendar_links(self, db: Session, *, user_id: str) -> list[CalendarEventLink]:
        return list(db.scalars(select(CalendarEventLink).where(CalendarEventLink.user_id == user_id)).all())

    def add_calendar_link(self, db: Session, row: CalendarEventLink) -> None:
        db.add(row)

    def delete_calendar_links(self, db: Session, *, user_id: str) -> None:
        db.execute(delete(CalendarEventLink).where(CalendarEventLink.user_id == user_id))

    def list_leave_events(self, db: Session, *, user_id: str) -> list[CalendarLeaveEvent]:
        return list(db.scalars(select(CalendarLeaveEvent).where(CalendarLeaveEvent.user_id == user_id)).all())

    def add_leave_event(self, db: Session, row: CalendarLeaveEvent) -> None:
        db.add(row)

    def delete_leave_event(self, db: Session, row: CalendarLeaveEvent) -> None:
        db.delete(row)

    def get_leave_switch(self, db: Session, *, user_id: str) -> CalendarLeaveSwitch | None:
        # populate_existing: it may have changed while this session waited for the lock on the connection.
        return db.get(CalendarLeaveSwitch, user_id, populate_existing=True)

    def add_leave_switch(self, db: Session, row: CalendarLeaveSwitch) -> None:
        db.add(row)

    def delete_leave_switch_and_events(self, db: Session, *, user_id: str) -> None:
        for table in (CalendarLeaveSwitch, CalendarLeaveEvent):
            db.execute(delete(table).where(table.user_id == user_id))

    def last_import_at(self, db: Session, *, user_id: str, source: str) -> datetime | None:
        return db.scalar(
            select(func.max(ActivityLog.created_at)).where(
                ActivityLog.user_id == user_id,
                ActivityLog.source == source,
                # Meetings with a US34 key may come from the live calendar; a file import since then has a SyncState.
                ActivityLog.external_event_id.not_like("calendar:%:once"),
                ActivityLog.external_event_id.not_like("calendar:%:@%"),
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
