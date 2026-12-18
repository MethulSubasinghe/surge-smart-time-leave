from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.identity.models import (
    AccountRequestStatus,
    AccountRequestType,
    DepartmentCode,
    DepartmentKind,
    EmploymentType,
    UserRole,
)


class PrivacySettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    timesheet_suggestions_enabled: bool
    calendar_enabled: bool
    github_enabled: bool
    jira_enabled: bool
    share_activity_titles_with_manager: bool
    updated_at: datetime | None = None


class PrivacySettingsUpdate(BaseModel):
    timesheet_suggestions_enabled: bool | None = None
    calendar_enabled: bool | None = None
    github_enabled: bool | None = None
    jira_enabled: bool | None = None
    share_activity_titles_with_manager: bool | None = None


class UserCapabilities(BaseModel):
    can_manage_users: bool
    can_edit_users: bool
    can_submit_account_requests: bool
    can_review_account_requests: bool
    can_run_security_ops: bool
    can_manage_integrations: bool
    can_view_audit_logs: bool
    can_view_full_directory: bool
    can_export_payroll: bool
    is_project_manager: bool
    can_import_jira_projects: bool
    can_view_projects: bool
    can_approve_timesheets: bool = False


class UserOut(BaseModel):
    id: str
    email: EmailStr
    full_name: str
    role: UserRole
    department_code: DepartmentCode
    department_name: str
    department_kind: DepartmentKind
    job_title: str
    employment_type: EmploymentType
    weekly_capacity_hours: float
    paid_leave_eligible: bool
    contract_start_date: date | None = None
    contract_end_date: date | None = None
    manager_id: str | None = None
    manager_name: str | None = None
    is_active: bool
    is_locked: bool
    locked_until: datetime | None = None
    failed_login_attempts: int
    auth_provider: str = "google_sso"
    google_linked: bool = False
    avatar_url: str = ""
    jira_site_linked: bool = False
    jira_account_id: str = ""
    github_org_linked: bool = False
    github_username: str = ""
    last_login_at: datetime | None = None
    created_at: datetime
    privacy: PrivacySettingsOut | None = None
    capabilities: UserCapabilities | None = None


class GoogleAuthConfigOut(BaseModel):
    configured: bool
    redirect_uri: str
    allowed_domains: list[str] = Field(default_factory=list)
    personal_accounts_allowed: bool = True


class GoogleExchangeRequest(BaseModel):
    code: str = Field(..., min_length=10, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1)


class DemoLoginRequest(BaseModel):
    email: EmailStr


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class DemoAccountOut(BaseModel):
    email: EmailStr
    full_name: str
    role: UserRole
    department_code: DepartmentCode
    department_name: str
    job_title: str
    employment_type: EmploymentType
    weekly_capacity_hours: float
    badge: str
    summary: str


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=12, max_length=128)


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=12, max_length=128)
    reason: str = Field(..., min_length=3, max_length=255)


class UserCreateRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=12, max_length=128)
    role: UserRole
    department_code: DepartmentCode
    job_title: str = Field(default="", max_length=120)
    employment_type: EmploymentType = EmploymentType.FULL_TIME
    weekly_capacity_hours: float | None = Field(default=None, gt=0, le=80)
    paid_leave_eligible: bool | None = None
    contract_start_date: date | None = None
    contract_end_date: date | None = None


class UserUpdateRequest(BaseModel):
    email: EmailStr | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    job_title: str | None = Field(default=None, max_length=120)
    role: UserRole | None = None
    department_code: DepartmentCode | None = None
    employment_type: EmploymentType | None = None
    weekly_capacity_hours: float | None = Field(default=None, gt=0, le=80)
    paid_leave_eligible: bool | None = None
    contract_start_date: date | None = None
    contract_end_date: date | None = None


class UserStatusRequest(BaseModel):
    action: str = Field(..., pattern="^(activate|deactivate|unlock)$")
    reason: str = Field(..., min_length=3, max_length=255)


class SessionOut(BaseModel):
    id: str
    user_agent: str
    ip_address: str
    created_at: datetime
    expires_at: datetime
    is_current: bool = False


class DepartmentSummaryOut(BaseModel):
    id: str
    code: DepartmentCode
    name: str
    kind: DepartmentKind
    has_manager: bool
    description: str
    manager_id: str | None = None
    manager_name: str | None = None
    manager_email: str | None = None
    active_employee_count: int
    active_pm_count: int
    total_contracted_hours: float


class DepartmentHierarchyOut(BaseModel):
    department: DepartmentSummaryOut
    manager: UserOut | None = None
    members: list[UserOut] = Field(default_factory=list)


class OnboardingRequestCreate(BaseModel):
    email: EmailStr | None = None
    full_name: str = Field(..., min_length=2, max_length=160)
    role: UserRole
    department_code: DepartmentCode
    job_title: str = Field(default="", max_length=120)
    employment_type: EmploymentType = EmploymentType.FULL_TIME
    weekly_capacity_hours: float | None = Field(default=None, gt=0, le=80)
    paid_leave_eligible: bool | None = None
    contract_start_date: date | None = None
    contract_end_date: date | None = None
    reason: str = Field(..., min_length=3, max_length=255)


class LifecycleRequestCreate(BaseModel):
    target_user_id: str
    request_type: AccountRequestType
    reason: str = Field(..., min_length=3, max_length=255)


class AccountRequestReview(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    provisioned_email: EmailStr | None = None
    link_jira_site: bool = True
    link_github_org: bool = True
    unlink_jira_site: bool = True
    unlink_github_org: bool = True
    github_username: str = Field(default="", max_length=120)
    initial_password: str | None = Field(default=None, max_length=128)
    review_note: str = Field(default="", max_length=255)


class ProvisionWorktoolsRequest(BaseModel):
    link_jira_site: bool = True
    link_github_org: bool = True
    github_username: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=255)


class AccountRequestOut(BaseModel):
    id: str
    request_type: AccountRequestType
    status: AccountRequestStatus
    requested_by_user_id: str
    requested_by_name: str
    requested_by_email: str
    reviewed_by_user_id: str | None = None
    reviewed_by_name: str | None = None
    target_user_id: str | None = None
    target_user_name: str | None = None
    target_user_email: str | None = None
    payload_json: dict[str, Any] = Field(default_factory=dict)
    reason: str
    review_note: str
    created_at: datetime
    reviewed_at: datetime | None = None


class AuditLogOut(BaseModel):
    id: str
    event_type: str
    actor_user_id: str | None = None
    actor_email: str | None = None
    target_user_id: str | None = None
    ip_address: str
    user_agent: str
    status: str
    detail: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
