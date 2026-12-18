from datetime import datetime

from pydantic import BaseModel, Field

from app.modules.integrations.models import WorktoolProvider
from app.modules.projects.models import (
    ProjectStatus,
    ResourceAccessLevel,
    ResourceAccessStatus,
)


class JiraCatalogProjectOut(BaseModel):
    jira_project_id: str
    key: str
    name: str
    description: str
    project_type: str
    lead_name: str
    jira_url: str
    atlassian_team_name: str = ""
    inferred_sector_code: str = ""
    matched_github_repo: str = ""
    already_imported: bool = False
    imported_department_name: str | None = None


class JiraAutoSyncResultOut(BaseModel):
    imported_count: int
    updated_count: int
    unmatched_keys: list[str] = Field(default_factory=list)
    projects: list["ProjectOut"] = Field(default_factory=list)


class ProjectImportJiraRequest(BaseModel):
    jira_project_key: str = Field(..., min_length=1, max_length=32)
    project_manager_id: str = Field(..., min_length=1)
    github_repo: str = Field(default="", max_length=200)


class ProjectAssignPMRequest(BaseModel):
    project_manager_id: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=3, max_length=255)


class ProjectLinkRepoRequest(BaseModel):
    github_repo: str = Field(default="", max_length=200)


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
    jira_project_id: str
    name: str
    description: str
    jira_project_type: str
    jira_lead_name: str
    jira_url: str
    atlassian_team_name: str = ""
    github_repo: str
    department_code: str
    department_name: str
    status: ProjectStatus
    imported_by_user_id: str
    imported_by_name: str
    imported_by_email: str
    project_manager_id: str
    project_manager_name: str
    project_manager_email: str
    pm_detected: bool = True
    last_synced_at: datetime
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
