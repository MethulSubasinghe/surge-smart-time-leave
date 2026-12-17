from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.modules.timesheets.models import LineSource, LineStatus, TimesheetStatus


class ManualLineRequest(BaseModel):
    project_id: str | None = None  # None = Internal
    # Free text: 6.0.1 lets HR add types beyond the preset list (e.g. "fire-safety training").
    type: str = Field(..., min_length=2, max_length=64)
    day: date
    hours: Decimal = Field(..., gt=0, le=24)
    note: str = Field(default="", max_length=500)


class LineUpdateRequest(BaseModel):
    hours: Decimal | None = Field(default=None, ge=0, le=24)
    status: Literal["confirmed", "removed"] | None = None
    note: str | None = Field(default=None, max_length=500)


class SubmitRequest(BaseModel):
    acknowledge_under_cap: bool = False


# Hours go out as float: every value is a whole quarter, exact in binary.
class LineOut(BaseModel):
    id: str
    day: date
    project_id: str | None
    type: str
    hours: float
    source: LineSource
    status: LineStatus
    was_hours: float | None
    note: str
    evidence_ids: list[str]
    flags: list[str]


class DayOut(BaseModel):
    day: date
    cap_hours: float
    total_hours: float
    unassigned_hours: float


class GroupOut(BaseModel):
    project_id: str | None  # None = Internal
    name: str
    lines: list[LineOut]


class TimesheetOut(BaseModel):
    id: str
    user_id: str
    week_start: date
    status: TimesheetStatus
    submitted_at: datetime | None
    return_reason: str
    days: list[DayOut]
    groups: list[GroupOut]
