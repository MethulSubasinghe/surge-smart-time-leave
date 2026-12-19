from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.modules.timesheets.models import EntrySource, SliceStatus, TimesheetStatus


class TimesheetProjectOptionOut(BaseModel):
    id: str
    code: str
    name: str
    github_repo: str = ""
    project_manager_name: str = ""
    pm_detected: bool = False


class TimesheetEntryCreate(BaseModel):
    entry_date: date
    project_id: str | None = None
    task_key: str = Field(default="", max_length=64)
    title: str = Field(..., min_length=1, max_length=240)
    notes: str = Field(default="", max_length=1000)
    hours: float


class TimesheetEntryUpdate(BaseModel):
    entry_date: date | None = None
    project_id: str | None = None
    clear_project: bool = False
    task_key: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=240)
    notes: str | None = Field(default=None, max_length=1000)
    hours: float | None = None


class TimesheetEntryOut(BaseModel):
    id: str
    timesheet_id: str
    entry_date: date
    project_id: str | None = None
    project_code: str = ""
    project_name: str = ""
    task_key: str = ""
    title: str
    notes: str = ""
    hours: float
    source: EntrySource
    is_suggested: bool
    user_edited: bool
    evidence_json: list[dict[str, Any]] = Field(default_factory=list)
    approval_slice_id: str | None = None
    slice_status: SliceStatus | None = None
    locked: bool = False


class ApprovalSliceSummaryOut(BaseModel):
    id: str
    scope_type: str
    project_id: str | None = None
    project_code: str = ""
    project_name: str = ""
    approver_user_id: str | None = None
    approver_name: str = ""
    approver_role: str
    status: SliceStatus
    total_hours: float
    decision_note: str = ""
    decided_by_name: str | None = None
    decided_at: datetime | None = None


class TimesheetOut(BaseModel):
    id: str
    user_id: str
    employee_name: str
    employee_email: str
    department_name: str
    weekly_capacity_hours: float
    week_start_date: date
    week_end_date: date
    status: TimesheetStatus
    total_hours: float
    suggestions_enabled: bool
    warnings: list[str] = Field(default_factory=list)
    available_projects: list[TimesheetProjectOptionOut] = Field(default_factory=list)
    entries: list[TimesheetEntryOut] = Field(default_factory=list)
    slices: list[ApprovalSliceSummaryOut] = Field(default_factory=list)
    submitted_at: datetime | None = None
    updated_at: datetime
    is_current_week: bool = True
    friday_only_submission: bool = True
    can_submit_today: bool = True
    submission_blocked_reason: str = ""


class TimesheetPolicyOut(BaseModel):
    friday_only_submission: bool
    is_friday_today: bool
    can_submit_today: bool
    updated_at: datetime


class TimesheetPolicyUpdate(BaseModel):
    friday_only_submission: bool


class ApprovalSliceDetailOut(BaseModel):
    id: str
    timesheet_id: str
    employee_id: str
    employee_name: str
    employee_email: str
    employee_department: str
    employee_role: str
    weekly_capacity_hours: float
    week_start_date: date
    week_end_date: date
    scope_type: str
    project_id: str | None = None
    project_code: str = ""
    project_name: str = ""
    approver_role: str
    approver_name: str = ""
    status: SliceStatus
    total_hours: float
    decision_note: str = ""
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    titles_hidden_by_privacy: bool = False
    entries: list[TimesheetEntryOut] = Field(default_factory=list)


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)
