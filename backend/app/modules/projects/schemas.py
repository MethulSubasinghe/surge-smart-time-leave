from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.modules.projects.models import (
    AccessRequestStatus,
    AccessRequestType,
    ExternalIdentityStatus,
    ExternalProvider,
    MembershipStatus,
    ProjectStatus,
    ResourceKind,
    ResourceStatus,
    RevokeReason,
)


class ProjectCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32, pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,31}$")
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


class ProjectBriefOut(BaseModel):
    id: str
    code: str
    name: str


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


class AllocationSetRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=36)
    # Required, so leaving it out never clears an allocation by accident; null = "not set".
    hours: Decimal | None = Field(..., ge=0, le=60, multiple_of=Decimal("0.25"))


class MemberAllocationOut(BaseModel):
    user_id: str
    user_name: str
    hours: float | None  # None = not set
    weekly_capacity_hours: float
    total_allocated_hours: float  # over all projects that week, this one included


class ProjectAllocationsOut(BaseModel):
    project_id: str
    week_start: date
    members: list[MemberAllocationOut]


class MyAllocationOut(BaseModel):
    project_id: str
    project_code: str
    project_name: str
    hours: float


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


class AccessRequestCreateRequest(BaseModel):
    resource_id: str = Field(..., min_length=1)
    target_user_id: str = Field(..., min_length=1)
    reason: str = Field(default="", max_length=500)


class AccessRequestReviewRequest(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    review_note: str = Field(default="", max_length=500)
    # Tool account, needed on the first approved GitHub/Jira request for a person.
    handle: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = None


class AccessRequestOut(BaseModel):
    id: str
    type: AccessRequestType
    status: AccessRequestStatus
    project_id: str
    project_code: str
    resource_id: str
    resource_kind: ResourceKind
    resource_ref: str
    target_user_id: str
    target_user_name: str
    requested_by_user_id: str | None  # None on a revoke: the app raised it, requested_by_name is "System"
    requested_by_name: str
    reviewed_by_user_id: str | None = None
    reason: str  # on a revoke: revoke_reason as a sentence
    revoke_reason: RevokeReason | None = None
    # On a pending revoke in IT's queue: what IT does by hand, because this app changes nothing in the tool.
    manual_step: str | None = None
    review_note: str
    expires_at: date | None = None
    created_at: datetime
    reviewed_at: datetime | None = None
    # Live: does the person have a linked tool account for this resource's tool? Always true for kinds
    # that need none (e.g. test_environment). False on an approved grant = "waiting for them to connect".
    # Also true on a revoke and on a grant that was revoked since: there is nothing to wait for.
    account_linked: bool = True


class ProjectCloseRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class ExternalIdentityOut(BaseModel):
    id: str
    user_id: str
    provider: ExternalProvider
    handle: str
    email: str | None = None
    status: ExternalIdentityStatus
    created_at: datetime


class ExternalIdentityUpdateRequest(BaseModel):
    """IT correction of a recorded tool account (US30); same rules as recording it on approval."""

    handle: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = None

    @model_validator(mode="after")
    def _something(self):
        if self.handle is None and self.email is None:
            raise ValueError("Send a handle, an email or both.")
        return self
