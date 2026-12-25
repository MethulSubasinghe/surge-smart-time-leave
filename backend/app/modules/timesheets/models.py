# Timesheets vertical domain module: weekly timesheet, suggested and manual lines (US18, US08, US09).
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, Text, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JSONDocument


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimesheetStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    PM_APPROVED = "pm_approved"
    APPROVED = "approved"
    RETURNED = "returned"


class LineSource(str, Enum):
    CALENDAR = "calendar"
    JIRA = "jira"
    GITHUB = "github"
    APP = "app"  # in-app actions (US35), always an estimate
    MANUAL = "manual"


class LineStatus(str, Enum):
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    EDITED = "edited"
    REMOVED = "removed"


class ApprovalDecision(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    RETURNED = "returned"
    SUPERSEDED = "superseded"  # an earlier chain, ended by a return


class Timesheet(Base):
    """One employee's Saturday-Friday week (sprint-1-flow-concept.md 6.0)."""

    __tablename__ = "timesheets_timesheets"
    __table_args__ = (UniqueConstraint("user_id", "week_start", name="uq_timesheet_user_week"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)  # a Saturday
    status: Mapped[str] = mapped_column(String(16), default=TimesheetStatus.DRAFT.value, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class TimesheetLine(Base):
    """One day's hours on a project (project_id None = Internal), suggested or manual."""

    __tablename__ = "timesheets_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=LineStatus.SUGGESTED.value, nullable=False)
    was_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)  # original suggestion
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    evidence_ids: Mapped[list] = mapped_column(JSONDocument, default=list, nullable=False)
    flags: Mapped[list] = mapped_column(JSONDocument, default=list, nullable=False)  # suggestion flags, or ["overtime"]


class GroupApproval(Base):
    """
    One step of a submission's approval chain (sprint-1-flow-concept.md 6.1).

    project_id set: that project's group, approved by its PM. project_id None: the final step
    (sector manager, or Leadership for a manager's own sheet); it also covers Internal hours and
    any group the employee manages themselves, and opens only when no project step is pending.
    """

    __tablename__ = "timesheets_group_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approver_user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    decision: Mapped[str] = mapped_column(String(16), default=ApprovalDecision.PENDING.value, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VarianceReason(Base):
    """
    One allocated project of a submitted sheet (US33). The allocation is copied at submission, so a later
    change by the PM never alters what the approvers compare. reason "" = the difference needed none.
    """

    __tablename__ = "timesheets_variance_reasons"
    __table_args__ = (UniqueConstraint("timesheet_id", "project_id", name="uq_variance_sheet_project"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    project_id: Mapped[str] = mapped_column(String(36), nullable=False)
    allocated_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)


class LeaveEntry(Base):
    """
    Leave or holiday hours of one day, copied when the sheet is submitted (US07), so leave decided later
    never changes a submitted sheet. While the sheet is editable they are read live from leave instead.
    """

    __tablename__ = "timesheets_leave_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    timesheet_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("timesheets_timesheets.id"), index=True, nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # leave | holiday, never the leave type
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    leave_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # None = holiday


class VarianceSetting(Base):
    """One row (id 1), written when HR first changes the limits; until then the service's defaults apply."""

    __tablename__ = "timesheets_variance_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    percent: Mapped[int] = mapped_column(Integer, nullable=False)
