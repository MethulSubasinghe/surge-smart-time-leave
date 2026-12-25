from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator, model_validator

from app.modules.leave.models import LeavePart, LeaveRequestStatus

QuarterHours = Annotated[Decimal, Field(ge=0, le=2000, multiple_of=Decimal("0.25"))]
# SQLite returns naive UTC; without a zone the browser would show it as local time.
UtcDatetime = Annotated[datetime, AfterValidator(lambda v: v if v.tzinfo else v.replace(tzinfo=timezone.utc))]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
LeaveDate = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]


class LeaveTypeCreateRequest(BaseModel):
    code: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: Name
    is_paid: bool = True
    balance_limited: bool
    request_limit_hours: QuarterHours | None = None

    @model_validator(mode="after")
    def _one_limit(self):
        if self.balance_limited and self.request_limit_hours is not None:
            raise ValueError("A type has a yearly balance or a limit per request, not both.")
        if not self.is_paid and (self.balance_limited or self.request_limit_hours is not None):
            raise ValueError("An unpaid type has no limit.")
        return self


class LeaveTypeUpdateRequest(BaseModel):
    is_active: bool | None = None
    request_limit_hours: QuarterHours | None = None


class LeaveTypeOut(BaseModel):
    id: str
    code: str
    name: str
    is_paid: bool
    balance_limited: bool
    request_limit_hours: float | None  # for a 40h week
    is_active: bool


class LeavePolicyCreateRequest(BaseModel):
    type_id: str = Field(..., min_length=1)
    hours_per_year: QuarterHours
    effective_from: date


class LeavePolicyOut(BaseModel):
    id: str
    type_id: str
    hours_per_year: float  # for a 40h week
    effective_from: date
    created_by_name: str | None  # None = system default
    created_at: UtcDatetime


class HolidayCreateRequest(BaseModel):
    day: date
    name: Name


class HolidayOut(BaseModel):
    id: str
    day: date
    name: str


class AdjustmentCreateRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    type_id: str = Field(..., min_length=1)
    year: int = Field(..., ge=2000, le=2100)
    hours: Decimal = Field(..., ge=-2000, le=2000, multiple_of=Decimal("0.25"))
    reason: Reason

    @model_validator(mode="after")
    def _not_zero(self):
        if self.hours == 0:
            raise ValueError("The adjustment cannot be 0 hours.")
        return self


class AdjustmentOut(BaseModel):
    id: str
    user_id: str
    user_name: str
    type_id: str
    year: int
    hours: float
    reason: str
    created_by_name: str
    created_at: UtcDatetime


class BalanceOut(BaseModel):
    type_id: str
    type_code: str
    type_name: str
    is_active: bool
    entitlement_hours: float
    adjustment_hours: float
    used_hours: float
    pending_hours: float
    available_hours: float


class BalancesOut(BaseModel):
    user_id: str
    user_name: str
    year: int
    paid_leave_eligible: bool
    balances: list[BalanceOut]


# ---------- Requests (US05, US06) ----------


class LeavePreviewRequest(BaseModel):
    type_id: str = Field(..., min_length=1)
    start_date: LeaveDate
    end_date: LeaveDate
    part: LeavePart = LeavePart.FULL
    # Only for part "custom", in business time.
    start_time: time | None = None
    end_time: time | None = None

    @field_validator("start_time", "end_time")
    @classmethod
    def _no_offset(cls, value: time | None) -> time | None:
        if value is not None and value.tzinfo is not None:
            raise ValueError("Give the time without a time zone.")
        return value


class LeaveCreateRequest(LeavePreviewRequest):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    # New for each filled-in form, the same when that form is sent again.
    client_request_id: str = Field(..., min_length=8, max_length=64)


class ApproveRequest(BaseModel):
    # The figure on the approver's screen: a worse one is never approved silently.
    unpaid_hours: QuarterHours
    keep_paid: bool = False
    paid_reason: Reason | None = None

    @model_validator(mode="after")
    def _reason_to_keep_paid(self):
        if self.keep_paid and self.paid_reason is None:
            raise ValueError("Give a reason to keep the hours above the balance paid.")
        return self


class RejectRequest(BaseModel):
    reason: Reason


class SignOffRequest(BaseModel):
    approve: bool
    reason: Reason
    unpaid_hours: QuarterHours  # as in ApproveRequest


class CancelRequest(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class CancellationDecisionRequest(BaseModel):
    approve: bool
    reason: Reason | None = None

    @model_validator(mode="after")
    def _reason_to_refuse(self):
        if not self.approve and self.reason is None:
            raise ValueError("Give a reason to refuse the cancellation.")
        return self


class InterpretRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)


class InterpretOut(BaseModel):
    """Values for the request form, or one question. Nothing is saved; the person still previews and sends the form."""

    type_id: str | None
    start_date: date | None
    end_date: date | None
    part: LeavePart | None
    start_time: time | None
    end_time: time | None
    question: str | None


class LeaveDayOut(BaseModel):
    day: date
    start_time: time | None  # None on a day that counts no hours
    end_time: time | None
    hours: float
    paid_hours: float
    unpaid_hours: float


class BalanceChangeOut(BaseModel):
    year: int
    before_hours: float
    after_hours: float


class LeaveWeekOut(BaseModel):
    week_start: date
    available_hours: float  # with this leave taken; pending leave is not subtracted
    planned_hours: float | None  # None = no project manager planned hours
    short_hours: float


class LeaveWarningOut(BaseModel):
    code: Literal["over_balance", "teammates_absent", "below_allocation", "future_sick"]
    message: str


class LeaveFigures(BaseModel):
    start_date: date
    end_date: date
    part: LeavePart
    days: list[LeaveDayOut]
    total_hours: float
    paid_hours: float
    unpaid_hours: float
    balances: list[BalanceChangeOut]  # one per year; empty for a type without a yearly balance
    weeks: list[LeaveWeekOut]
    warnings: list[LeaveWarningOut]


class LeavePreviewOut(LeaveFigures):
    approver_name: str


class LeaveApprovalOut(LeaveFigures):
    """
    What the approver or the sign-off person needs; the private reasons are for the approver only. At stage
    "cancellation" the hours are the approved ones and balances show what agreeing gives back.
    """

    id: str
    stage: Literal["approval", "signoff", "cancellation"]
    user_id: str
    user_name: str
    type_name: str
    submitted_at: UtcDatetime
    reason: str | None  # None at sign-off
    paid_reason: str | None  # the approver's justification, at sign-off
    can_keep_paid: bool
    cancellation_reason: str | None = None  # the employee's, "" when none was given; only at stage "cancellation"


class CancellationOut(BaseModel):
    reason: str
    approved: bool | None  # None = waiting for the approver
    decision_reason: str
    approver_name: str  # who has to decide it, or who did
    requested_at: UtcDatetime


class PaidExceptionOut(BaseModel):
    hours: float
    approved: bool | None  # None = waiting for sign-off
    signoff_reason: str


class LeaveRequestOut(BaseModel):
    """The person's own request. Hours of an approved paid exception are in paid_hours."""

    id: str
    type_id: str
    type_name: str
    status: LeaveRequestStatus
    start_date: date
    end_date: date
    part: LeavePart
    days: list[LeaveDayOut]
    total_hours: float
    paid_hours: float
    unpaid_hours: float
    reason: str
    approver_name: str  # of the leave itself; a cancellation has its own
    decision_reason: str
    paid_exception: PaidExceptionOut | None
    cancellation: CancellationOut | None  # the latest one; approved=False means refused, so the leave is still valid
    can_withdraw: bool
    submitted_at: UtcDatetime


class LeaveDecisionOut(BaseModel):
    id: str
    status: LeaveRequestStatus


class HrLeaveRequestOut(BaseModel):
    """For HR: neither the type nor the reason."""

    id: str
    user_id: str
    user_name: str
    status: LeaveRequestStatus
    start_date: date
    end_date: date
    total_hours: float
    paid_hours: float
    unpaid_hours: float
    approver_name: str
    approver_active: bool  # False = waiting for a decision that nobody can take now
    submitted_at: UtcDatetime
