from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.modules.timesheets.models import LineSource, LineStatus, TimesheetStatus


class ManualLineRequest(BaseModel):
    project_id: str | None = Field(default=None, min_length=1, max_length=36)  # None = Internal
    # Free text: 6.0.1 lets HR add types beyond the preset list (e.g. "fire-safety training").
    type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=64)]
    day: date
    hours: Decimal = Field(..., gt=0, le=24)
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    overtime: bool = False  # outside the normal day limit; the note is then the required reason (US36)


class LineUpdateRequest(BaseModel):
    hours: Decimal | None = Field(default=None, ge=0, le=24)
    status: Literal["confirmed", "removed"] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class SubmitRequest(BaseModel):
    acknowledge_under_cap: bool = False
    # project_id -> why its hours differ from the allocation (US33); a blank reason counts as missing.
    variance_reasons: dict[str, Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = {}


class ReturnRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=400)


class LeaveCorrectionRequest(BaseModel):
    """HR changes approved leave that has started or is in a submitted week, or only returns the sheets that lack it."""

    leave_request_id: str = Field(..., min_length=1, max_length=36)
    action: Literal["cancel", "remove_days", "return_sheets"]
    days: list[date] = Field(default=[], max_length=60)  # only for remove_days
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

    @model_validator(mode="after")
    def _days_only_to_remove(self):
        if bool(self.days) != (self.action == "remove_days"):
            raise ValueError("Give the days to remove with remove_days, and with no other action.")
        return self


class LeaveCorrectionOut(BaseModel):
    leave_request_id: str
    action: str
    returned_weeks: list[date]  # the weeks whose timesheet went back to the employee


class LeaveWeekHoursOut(BaseModel):
    week_start: date
    hours: float


class LeaveCorrectionNeededOut(BaseModel):
    """Approved leave that a submitted or approved timesheet does not show. Never the type or a reason."""

    leave_request_id: str
    user_id: str
    user_name: str
    weeks: list[LeaveWeekHoursOut]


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
    overtime: bool


class TimeOffOut(BaseModel):
    """Leave or a holiday on one day. Never the type of leave or a reason: approvers see this too."""

    day: date
    kind: Literal["leave", "holiday"]
    hours: float
    start: time
    end: time


class DayOut(BaseModel):
    day: date
    cap_hours: float  # what is left for work after leave and holidays
    total_hours: float  # normal hours only, so total_hours > cap_hours always means a day to fix
    unassigned_hours: float
    overtime_hours: float


class GroupOut(BaseModel):
    project_id: str | None  # None = Internal
    name: str
    lines: list[LineOut]


class ProjectHoursOut(BaseModel):
    """
    Allocated versus actual on one project: every project with an allocation or with counted hours.
    actual_hours includes overtime: it is work on that project too.
    """

    project_id: str
    project_code: str
    name: str
    allocated_hours: float | None  # None = not set
    actual_hours: float
    variance_reason: str | None


class TimesheetOut(BaseModel):
    id: str
    user_id: str
    week_start: date
    status: TimesheetStatus
    submitted_at: datetime | None
    return_reason: str
    normal_hours: float  # the week, without overtime
    overtime_hours: float
    days: list[DayOut]
    groups: list[GroupOut]
    allocations: list[ProjectHoursOut]
    time_off: list[TimeOffOut]
    # Evidence id -> why it is on no line: too_short | outside_hours | overlap | in_block | day_full | weekend |
    # not_attending | covered | locked | on_leave | holiday. Employee view only.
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
    overtime: bool


class ApprovalGroupOut(BaseModel):
    project_id: str | None  # None = Internal
    name: str
    normal_hours: float
    overtime_hours: float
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
    allocations: list[ProjectHoursOut]  # a project step has only its own project
    time_off: list[TimeOffOut]


class ApprovalDecisionOut(BaseModel):
    id: str
    decision: str
    timesheet_id: str
    timesheet_status: TimesheetStatus


class VarianceSettings(BaseModel):
    """A reason is needed when the difference is more than `hours`, or more than `percent` of the allocation."""

    hours: Annotated[float, Field(ge=0, le=60, multiple_of=0.25)]
    percent: Annotated[int, Field(ge=0, le=100)]
