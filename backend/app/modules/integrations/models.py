# Integrations vertical domain module: signed GitHub/Jira webhooks, .ics calendar import and employee evidence (US15, US16, US17).
import uuid
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import Boolean, Date, DateTime, Integer, String, Text, UniqueConstraint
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


class SyncErrorCode(str, Enum):
    """Why the last import failed: our own words, never a provider's or parser's text (US19)."""

    FILE_TOO_LARGE = "file_too_large"
    NOT_A_CALENDAR = "not_a_calendar"
    IMPORT_CONFLICT = "import_conflict"
    UNEXPECTED = "unexpected"
    # Live calendar (US34)
    GOOGLE_ACCESS_ENDED = "google_access_ended"
    GOOGLE_PERMISSION = "google_permission"
    GOOGLE_RATE_LIMITED = "google_rate_limited"
    GOOGLE_UNAVAILABLE = "google_unavailable"
    GOOGLE_SETUP = "google_setup"


class RecoveryAction(str, Enum):
    """What the person can do about a source; the screen words it (US19)."""

    TURN_ON_COLLECTION = "turn_on_collection"
    CONNECT_ACCOUNT = "connect_account"
    ASK_IT_TO_LINK = "ask_it_to_link"
    EXPORT_SHORTER_PERIOD = "export_shorter_period"
    CHOOSE_ICS_FILE = "choose_ics_file"
    TRY_AGAIN = "try_again"
    RECONNECT_CALENDAR = "reconnect_calendar"
    TRY_AGAIN_LATER = "try_again_later"
    ASK_IT = "ask_it"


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


class SyncState(Base):
    """
    How the last import of one source went for one person (US19). Times and our own error code only.

    source is "calendar" for the .ics file and "google_calendar" for the live calendar; the evidence of both is
    "calendar". "google_leave" is writing approved leave to the live calendar (US24). GitHub and Jira push to us and
    have no row: their last activity comes from ActivityLog.
    """

    __tablename__ = "integrations_sync_states"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)


class CalendarConnection(Base):
    """A person's live Google Calendar (US34). Deleted when they disconnect or their account is deactivated."""

    __tablename__ = "integrations_calendar_connections"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # New on every connect, so a sync that started before it cannot write its result.
    connection_id: Mapped[str] = mapped_column(String(36), default=_uuid_str, nullable=False)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, nullable=False)  # only through encrypt_secret
    scopes: Mapped[str] = mapped_column(Text, nullable=False)  # as granted, separated by spaces
    sync_token: Mapped[str | None] = mapped_column(Text, nullable=True)  # None = read the whole period
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)  # the period sync_token was made for
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class CalendarLeaveSwitch(Base):
    """
    The person's switch for approved leave in their Google Calendar (US24). Only read for a decision or changed while
    the CalendarConnection row is locked. Stays when they connect again; deleted when they disconnect or leave.
    """

    __tablename__ = "integrations_calendar_leave_switches"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)  # only Google's consent screen turns it on
    # One writer at a time, without holding a lock while Google answers; it ends by itself after a crash.
    writing_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LeaveEventStatus(str, Enum):
    PENDING = "pending"
    WRITTEN = "written"
    FAILED = "failed"


class CalendarLeaveEvent(Base):
    """
    One entry for approved leave in the person's Google Calendar (US24). Stored before Google is asked, so an entry
    whose answer was lost is known too. Stays when the person connects again: it is what still has to be removed.
    Deleted when they disconnect or leave.
    """

    __tablename__ = "integrations_calendar_events"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    leave_request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=LeaveEventStatus.PENDING.value, nullable=False)
    last_day: Mapped[date | None] = mapped_column(Date, nullable=True)  # as last written; the first is in the id
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # failed ones since the last success


class CalendarEventLink(Base):
    """
    Which evidence a Google entry became (US34): Google may report a deleted entry by its id alone, and a meeting
    with a link belongs to the live calendar, so a file does not change it. Deleted with the connection.
    """

    __tablename__ = "integrations_calendar_event_links"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(1024), primary_key=True)
    recurring_event_id: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    activity_id: Mapped[str] = mapped_column(String(36), nullable=False)
