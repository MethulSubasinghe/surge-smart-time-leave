import uuid
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, JSONDocument


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimesheetStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    PARTIALLY_APPROVED = "partially_approved"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"


class SliceStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class EntrySource(str, Enum):
    MANUAL = "manual"
    JIRA = "jira"
    GITHUB = "github"
    JIRA_GITHUB = "jira_github"
    GOOGLE_CALENDAR = "google_calendar"
    SURGE_PORTAL = "surge_portal"


class Timesheet(Base):
    """
    A single employee's weekly timesheet (Mon-Sun).
    Entries may span multiple projects plus internal/non-project tasks; upon submission,
    the timesheet automatically splits into per-approver TimesheetApprovalSlice records.
    """

    __tablename__ = "timesheets_timesheets"
    __table_args__ = (
        UniqueConstraint("user_id", "week_start_date", name="uq_timesheet_user_week"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    week_start_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    week_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=TimesheetStatus.DRAFT.value, index=True, nullable=False
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    entries: Mapped[list["TimesheetEntry"]] = relationship(
        "TimesheetEntry", back_populates="timesheet", cascade="all, delete-orphan"
    )
    slices: Mapped[list["TimesheetApprovalSlice"]] = relationship(
        "TimesheetApprovalSlice", back_populates="timesheet", cascade="all, delete-orphan"
    )


class TimesheetApprovalSlice(Base):
    """
    Per-approver slice of an employee's submitted timesheet:
    - Project work -> routed ONLY to that project's PM (sees only their project's entries)
    - Internal / non-project work -> routed straight to the Sector/Department Manager
    - PM timesheets -> routed to Sector Manager
    - Manager timesheets -> routed to Leadership
    """

    __tablename__ = "timesheets_approval_slices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    scope_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # project | internal | manager_review | leadership_review
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=True
    )
    project_code: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    project_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)

    approver_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=True
    )
    approver_role: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False
    )  # project_manager | manager | leadership

    status: Mapped[str] = mapped_column(
        String(24), default=SliceStatus.PENDING.value, index=True, nullable=False
    )
    total_hours: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    decision_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    timesheet: Mapped[Timesheet] = relationship("Timesheet", back_populates="slices")
    entries: Mapped[list["TimesheetEntry"]] = relationship(
        "TimesheetEntry", back_populates="approval_slice"
    )


class TimesheetEntry(Base):
    """
    A singular task entry on a weekly timesheet (either suggested from cross-referenced
    Jira/GitHub/Surge Calendar logs, or manually added/edited by the employee).
    """

    __tablename__ = "timesheets_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    entry_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=True
    )
    task_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    hours: Mapped[float] = mapped_column(Float, nullable=False)

    source: Mapped[str] = mapped_column(
        String(32), default=EntrySource.MANUAL.value, nullable=False
    )
    is_suggested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    user_edited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(200), default="", index=True, nullable=False)
    evidence_json: Mapped[list] = mapped_column(JSONDocument, default=list, nullable=False)

    approval_slice_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("timesheets_approval_slices.id"), index=True, nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    timesheet: Mapped[Timesheet] = relationship("Timesheet", back_populates="entries")
    approval_slice: Mapped[TimesheetApprovalSlice | None] = relationship(
        "TimesheetApprovalSlice", back_populates="entries"
    )


class TimesheetPolicy(Base):
    """Singleton org-wide timesheet submission policy (Fridays-only toggle)."""

    __tablename__ = "timesheets_policy"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    friday_only_submission: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
