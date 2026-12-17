from datetime import date, datetime

from pydantic import BaseModel, Field

from app.modules.projects.models import (
    MembershipStatus,
    ProjectStatus,
    ResourceKind,
    ResourceStatus,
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


class MemberAddRequest(BaseModel):
    user_id: str = Field(..., min_length=1)


class MembershipOut(BaseModel):
    id: str
    project_id: str
    user_id: str
    user_name: str
    user_email: str
    start_date: date
    end_date: date | None = None
    status: MembershipStatus
    created_by_user_id: str
    created_at: datetime


class ResourceRegisterRequest(BaseModel):
    kind: ResourceKind
    ref: str = Field(..., min_length=1, max_length=255)


class ResourceOut(BaseModel):
    id: str
    project_id: str
    kind: ResourceKind
    ref: str
    status: ResourceStatus
    created_by_user_id: str
    created_at: datetime
