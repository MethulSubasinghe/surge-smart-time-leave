import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class LeavePart(str, Enum):
    FULL = "full"
    MORNING = "morning"
    AFTERNOON = "afternoon"
    CUSTOM = "custom"


class LeaveRequestStatus(str, Enum):
    PENDING = "pending"
    AWAITING_SIGNOFF = "awaiting_signoff"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    CANCELLATION_REQUESTED = "cancellation_requested"  # still approved until the manager agrees
    CANCELLED = "cancelled"


class LeaveType(Base):
    """
    A kind of leave (US03). Switched off, never deleted.

    balance_limited types have a yearly entitlement from LeavePolicy; request_limit_hours is a limit
    per request instead (bereavement: per event). Both are hours for a 40h week. Neither = no limit.
    """

    __tablename__ = "leave_types"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_paid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    balance_limited: Mapped[bool] = mapped_column(Boolean, nullable=False)
    request_limit_hours: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeavePolicy(Base):
    """Yearly hours of a balance-limited type for a 40h week, from a date. Added, never deleted; HR may correct the hours of one from this year on."""

    __tablename__ = "leave_policies"
    __table_args__ = (UniqueConstraint("type_id", "effective_from", name="uq_leave_policy_date"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    type_id: Mapped[str] = mapped_column(String(36), ForeignKey("leave_types.id"), nullable=False)
    hours_per_year: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    # None = a default created at startup
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeaveHoliday(Base):
    __tablename__ = "leave_holidays"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    day: Mapped[date] = mapped_column(Date, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeaveAccount(Base):
    """One row per person, holding no balance: it is the lock for everything that changes one (D2)."""

    __tablename__ = "leave_accounts"

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("identity_users.id"), primary_key=True)


class LeaveAdjustment(Base):
    """HR correction of one person's yearly balance. Never edited or deleted; add an opposite one."""

    __tablename__ = "leave_adjustments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    type_id: Mapped[str] = mapped_column(String(36), ForeignKey("leave_types.id"), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    created_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeaveRequest(Base):
    """A request for leave; its dates and hours are its LeaveRequestDay rows (US05)."""

    __tablename__ = "leave_requests"
    # Per person, so one person's id can never return another person's request.
    __table_args__ = (UniqueConstraint("user_id", "client_request_id", name="uq_leave_request_client_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    type_id: Mapped[str] = mapped_column(String(36), ForeignKey("leave_types.id"), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=LeaveRequestStatus.PENDING.value, index=True, nullable=False
    )
    source: Mapped[str] = mapped_column(String(16), default="form", nullable=False)
    # Private: only the person and their approver may read it.
    reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    approver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    decision_reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeaveRequestDay(Base):
    """
    Hours of one calendar day as calculated on submission; later policy or holiday changes leave them
    alone. Weekends and holidays inside the request have a row with 0 hours.

    paid_hours come from the balance. unpaid_hours are above it: they are paid after all when the
    request has an approved LeavePaidException, without ever counting against the balance.
    """

    __tablename__ = "leave_request_days"
    __table_args__ = (UniqueConstraint("request_id", "day", name="uq_leave_request_day"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    request_id: Mapped[str] = mapped_column(String(36), ForeignKey("leave_requests.id"), nullable=False)
    day: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    part: Mapped[str] = mapped_column(String(16), default=LeavePart.FULL.value, nullable=False)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    paid_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(0), nullable=False)
    unpaid_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(0), nullable=False)


class LeavePaidException(Base):
    """The approver's wish to keep the hours above the balance paid; someone else signs it off (US06)."""

    __tablename__ = "leave_paid_exceptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    request_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leave_requests.id"), unique=True, nullable=False
    )
    hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)  # the approver's justification
    approved: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None until signed off
    signoff_reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    signed_off_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    signed_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class LeaveCancellation(Base):
    """One round of asking to cancel approved leave (US12). A refused round stays as history; a new one gets its own row."""

    __tablename__ = "leave_cancellations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    request_id: Mapped[str] = mapped_column(String(36), ForeignKey("leave_requests.id"), index=True, nullable=False)
    # Who decides it: may be someone else than the approver of the leave, which stays on the request.
    approver_id: Mapped[str] = mapped_column(String(36), ForeignKey("identity_users.id"), nullable=False)
    # Private, like the reason of the request.
    reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    approved: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None until decided
    decision_reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("identity_users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
