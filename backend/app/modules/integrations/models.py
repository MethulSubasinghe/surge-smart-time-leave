# Integrations vertical domain module: signed GitHub/Jira webhooks, .ics calendar import and employee evidence (US15, US16, US17).
import uuid
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import Date, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EvidenceSource(str, Enum):
    GITHUB = "github"
    JIRA = "jira"
    CALENDAR = "calendar"
    APP = "app"  # the person's own actions in this app (US35), copied from successful audit rows


class EvidenceEventType(str, Enum):
    COMMIT = "commit"
    PULL_REQUEST = "pull_request"
    REVIEW = "review"
    ISSUE_TRANSITION = "issue_transition"
    MEETING = "meeting"
    APP_ACTION = "app_action"


class MatchStatus(str, Enum):
    MATCHED = "matched"
    NEEDS_PROJECT = "needs_project"
    AMBIGUOUS = "ambiguous"
    DISMISSED = "dismissed"
    INTERNAL = "internal"  # the employee placed it on the Internal group (project_id None)


class ActivityLog(Base):
    """
    One piece of evidence from a tool (US15, US17), matched to a person and maybe a project.

    occurred_at / ends_at are stored in UTC. detail (commit message, issue or meeting title)
    is private to the employee and must never reach a manager-facing response.
    """

    __tablename__ = "integrations_activity_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    source: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    external_event_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_actor: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    resource_ref: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    response: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Jira status transition (changelog fromString / toString)
    status_from: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status_to: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Jira only: actor (moved someone else's issue) | assignee (their issue, moved by someone else) | both
    role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    match_status: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class WebhookDelivery(Base):
    """Idempotency record: one row per accepted (source, delivery id)."""

    __tablename__ = "integrations_webhook_deliveries"
    __table_args__ = (UniqueConstraint("source", "delivery_id", name="uq_webhook_delivery"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    delivery_id: Mapped[str] = mapped_column(String(255), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)


class DiscardedEventCount(Base):
    """Daily count of events from unknown tool accounts (nothing else about them is kept)."""

    __tablename__ = "integrations_discarded_event_counts"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
