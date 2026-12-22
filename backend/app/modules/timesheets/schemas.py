from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.modules.timesheets.models import LineSource, LineStatus, TimesheetStatus


class ManualLineRequest(BaseModel):
    project_id: str | None = Field(default=None, min_length=1, max_length=36)  # None = Internal
    # Free text: 6.0.1 lets HR add types beyond the preset list (e.g. "fire-safety training").
    type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)]
    day: date
    hours: Decimal = Field(..., gt=0, le=24)
    note: str = Field(default="", max_length=500)


class LineUpdateRequest(BaseModel):
    hours: Decimal | None = Field(default=None, ge=0, le=24)
    status: Literal["confirmed", "removed"] | None = None
    note: str | None = Field(default=None, max_length=500)


class SubmitRequest(BaseModel):
    acknowledge_under_cap: bool = False


class ReturnRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=400)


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
    # Evidence id -> why it is on no line: too_short | outside_hours | overlap | in_block | day_full | weekend |
    # not_attending | covered | locked. Employee view only.
    evidence_notes: dict[str, str]


# Approver view (TC-24): hours, notes and source labels only. Never evidence ids or `detail`
# (commit messages, issue or meeting titles): those stay private to the employee.
class ApprovalLineOut(BaseModel):
    day: date
    type: str
    hours: float
    source_label: str  # from activity | from app activity | edited (was Xh) | manual
    note: str
    flags: list[str]


class ApprovalGroupOut(BaseModel):
    project_id: str | None  # None = Internal
    name: str
    lines: list[ApprovalLineOut]


class ApprovalOut(BaseModel):
    id: str
    timesheet_id: str
    stage: Literal["project", "final"]
    user_id: str
    employee_name: str
    week_start: date
    status: TimesheetStatus
    submitted_at: datetime | None
    groups: list[ApprovalGroupOut]


class ApprovalDecisionOut(BaseModel):
    id: str
    decision: str
    timesheet_id: str
    timesheet_status: TimesheetStatus
