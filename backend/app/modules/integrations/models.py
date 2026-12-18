import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JSONDocument


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorktoolProvider(str, Enum):
    JIRA = "jira"
    GITHUB = "github"
    GOOGLE_CALENDAR = "google_calendar"


class ConnectionStatus(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTED = "connected"
    ERROR = "error"


class OrgWorktoolConnection(Base):
    """
    Company-wide external worktool integration configured exclusively by IT.
    Tokens/secrets are encrypted at rest with Fernet (core.security.encrypt_secret).
    """

    __tablename__ = "integrations_org_connections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    provider: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=ConnectionStatus.DISCONNECTED.value, nullable=False
    )

    # Provider target identifiers (non-secret)
    base_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    organization_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    account_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(32), default="api_token", nullable=False)

    # Encrypted credentials (never returned in plaintext)
    secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secret_hint: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    secondary_secret_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secondary_secret_hint: Mapped[str] = mapped_column(String(32), default="", nullable=False)

    # Non-secret metadata (default project key, filter keyword, discovered repos/projects)
    config_json: Mapped[dict] = mapped_column(JSONDocument, default=dict, nullable=False)

    connected_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    last_test_message: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class UserCalendarConnection(Base):
    """
    Per-employee OAuth connection to Google Calendar or Microsoft Outlook / 365 Calendar.
    Reads events strictly from the employee's 'Surge' calendar/group (never personal events).
    """

    __tablename__ = "integrations_user_calendars"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_user_calendar_provider"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=ConnectionStatus.DISCONNECTED.value, nullable=False
    )
    account_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    # Matched 'Surge' calendar or calendarGroup IDs/names (JSON list for multi-calendar Surge groups)
    surge_calendar_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    surge_calendar_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    surge_calendar_ids_json: Mapped[list] = mapped_column(JSONDocument, default=list, nullable=False)

    access_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_message: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
