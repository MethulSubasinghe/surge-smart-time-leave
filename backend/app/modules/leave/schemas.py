from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

QuarterHours = Annotated[Decimal, Field(ge=0, le=2000, multiple_of=Decimal("0.25"))]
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
    created_at: datetime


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
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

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
    created_at: datetime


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
