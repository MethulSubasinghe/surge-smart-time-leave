from datetime import date
from typing import Literal

from pydantic import BaseModel


# Hours go out as float: every value is a whole quarter, exact in binary.
class WorkOut(BaseModel):
    approved_hours: float  # final approval given, overtime included
    approved_overtime_hours: float  # the part of approved_hours that is overtime
    submitted_hours: float  # submitted and not finally approved yet, overtime included


class CapacityHoursOut(WorkOut):
    scheduled_hours: float
    holiday_hours: float
    leave_hours: float  # approved leave
    available_hours: float  # scheduled - holiday - leave
    pending_leave_hours: float  # not subtracted


class CapacityRowOut(CapacityHoursOut):
    user_id: str
    user_name: str
    week_start: date


class CapacityOut(BaseModel):
    """Never a leave type or reason."""

    start: date
    end: date
    work_scope: Literal["all", "own_projects"]  # a project manager sees the hours worked on their own projects only
    rows: list[CapacityRowOut]  # by name, then week
    totals: CapacityHoursOut


class PlannedActualRowOut(WorkOut):
    user_id: str
    user_name: str
    week_start: date
    planned_hours: float | None  # None = not set, which is not 0
    difference_hours: float | None  # approved - planned
    variance_reason: str | None


class PlannedActualTotalsOut(WorkOut):
    planned_hours: float | None  # None when no row has a plan
    difference_hours: float | None  # sum of the rows with a plan
    approved_without_plan_hours: float  # approved = planned + difference + this


class PlannedActualOut(BaseModel):
    project_id: str
    project_code: str
    project_name: str
    start: date
    end: date
    rows: list[PlannedActualRowOut]  # by name, then week
    totals: PlannedActualTotalsOut


class UtilisationHoursOut(WorkOut):
    available_hours: float
    utilisation_percent: float | None  # None = not applicable


class DepartmentUtilisationOut(UtilisationHoursOut):
    department_code: str
    department_name: str


class ProjectUtilisationOut(UtilisationHoursOut):
    project_id: str | None  # None = Internal
    project_code: str
    project_name: str


class WorkTypeUtilisationOut(UtilisationHoursOut):
    type: str


class UtilisationOut(BaseModel):
    start: date
    end: date
    formula: str
    total: UtilisationHoursOut
    departments: list[DepartmentUtilisationOut]
    projects: list[ProjectUtilisationOut]
    work_types: list[WorkTypeUtilisationOut]


class ExportSummaryOut(BaseModel):
    """Totals of exactly the rows the CSV of the same filter has."""

    start: date
    end: date
    department_code: str | None
    time_zone: str
    row_count: int
    work_hours: float  # overtime not included
    overtime_hours: float
    leave_hours: float  # paid + unpaid + paid exception
    paid_leave_hours: float
    unpaid_leave_hours: float
    paid_exception_hours: float
