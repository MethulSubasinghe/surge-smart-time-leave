from datetime import date, datetime

from pydantic import BaseModel, Field

from app.modules.integrations.models import WorktoolProvider
from app.modules.projects.models import (
    ProjectStatus,
    ResourceAccessLevel,
    ResourceAccessStatus,
)


class ProjectCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{1,31}$")
    name: str = Field(..., min_length=3, max_length=160)
    client_name: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2000)
    project_manager_id: str = Field(..., min_length=1)
    start_date: date | None = None
    end_date: date | None = None
    justification: str = Field(..., min_length=3, max_length=500)


class ProjectReviewRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    review_note: str = Field(default="", max_length=500)


class ProjectAssignPMRequest(BaseModel):
    project_manager_id: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=3, max_length=255)


class ProjectManagerOptionOut(BaseModel):
    id: str
    email: str
    full_name: str
    department_code: str
    department_name: str
    weekly_capacity_hours: float


class ProjectOut(BaseModel):
    id: str
    code: str
    name: str
    client_name: str
    description: str
    department_code: str
    department_name: str
    status: ProjectStatus
    created_by_user_id: str
    created_by_name: str
    created_by_email: str
    project_manager_id: str
    project_manager_name: str
    project_manager_email: str
    reviewed_by_user_id: str | None = None
    reviewed_by_name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    justification: str
    review_note: str
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    member_count: int = 0
    pending_access_request_count: int = 0


class SectorEmployeeOptionOut(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    department_code: str
    department_name: str
    employment_type: str
    weekly_capacity_hours: float


class ProjectMemberCreateRequest(BaseModel):
    user_id: str = Field(..., min_length=1)
    role_on_project: str = Field(default="Contributor", min_length=2, max_length=120)


class ProjectMemberOut(BaseModel):
    id: str
    project_id: str
    user_id: str
    user_name: str
    user_email: str
    user_role: str
    employment_type: str
    weekly_capacity_hours: float
    role_on_project: str
    assigned_by_user_id: str
    assigned_by_name: str
    is_active: bool
    assigned_at: datetime


class ResourceAccessRequestCreate(BaseModel):
    target_user_id: str = Field(..., min_length=1)
    provider: WorktoolProvider
    resource_identifier: str = Field(..., min_length=2, max_length=200)
    access_level: ResourceAccessLevel = ResourceAccessLevel.WRITE
    external_username: str = Field(default="", max_length=120)
    justification: str = Field(..., min_length=3, max_length=500)


class ResourceAccessReviewRequest(BaseModel):
    decision: str = Field(..., pattern="^(grant|reject)$")
    review_note: str = Field(default="", max_length=500)


class ResourceAccessRevokeRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class ResourceAccessRequestOut(BaseModel):
    id: str
    project_id: str
    project_code: str
    project_name: str
    department_code: str
    department_name: str
    target_user_id: str
    target_user_name: str
    target_user_email: str
    requested_by_pm_id: str
    requested_by_pm_name: str
    reviewed_by_it_id: str | None = None
    reviewed_by_it_name: str | None = None
    provider: WorktoolProvider
    resource_identifier: str
    access_level: ResourceAccessLevel
    external_username: str
    justification: str
    status: ResourceAccessStatus
    worktool_sync_status: str
    worktool_sync_detail: str
    review_note: str
    created_at: datetime
    reviewed_at: datetime | None = None
