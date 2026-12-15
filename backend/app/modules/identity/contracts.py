"""
Public contract facade for modules/identity.

Downstream modules (integrations, timesheets, capacity, projects, leave, analytics)
MUST import only from this module instead of touching identity repositories/tables directly.
"""

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.modules.identity.models import DepartmentCode, UserRole
from app.modules.identity.repository import identity_repo


@dataclass(frozen=True)
class PmScopeDTO:
    elevation_id: str
    department_code: str
    project_scope_code: str
    project_scope_name: str
    project_id: str | None


@dataclass(frozen=True)
class UserSummaryDTO:
    id: str
    email: str
    full_name: str
    role: str
    department_code: str
    department_name: str
    employment_type: str
    weekly_capacity_hours: float
    paid_leave_eligible: bool
    manager_id: str | None
    is_active: bool
    active_pm_scopes: tuple[PmScopeDTO, ...] = field(default_factory=tuple)

    @property
    def is_project_manager(self) -> bool:
        return len(self.active_pm_scopes) > 0


@dataclass(frozen=True)
class PrivacyFlagsDTO:
    timesheet_suggestions_enabled: bool
    calendar_enabled: bool
    github_enabled: bool
    jira_enabled: bool
    share_activity_titles_with_manager: bool


class IdentityContract:
    """Read-only public query facade exposed by modules/identity."""

    def get_user_summary(self, db: Session, user_id: str) -> UserSummaryDTO | None:
        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            return None
        active_scopes = tuple(
            PmScopeDTO(
                elevation_id=e.id,
                department_code=e.department.code,
                project_scope_code=e.project_scope_code,
                project_scope_name=e.project_scope_name,
                project_id=e.project_id,
            )
            for e in user.pm_elevations
            if e.is_active
        )
        return UserSummaryDTO(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            department_code=user.department.code,
            department_name=user.department.name,
            employment_type=user.employment_type,
            weekly_capacity_hours=user.weekly_capacity_hours,
            paid_leave_eligible=user.paid_leave_eligible,
            manager_id=user.manager_id,
            is_active=user.is_active,
            active_pm_scopes=active_scopes,
        )

    def get_privacy_flags(self, db: Session, user_id: str) -> PrivacyFlagsDTO:
        setting = identity_repo.get_or_create_privacy(db, user_id)
        return PrivacyFlagsDTO(
            timesheet_suggestions_enabled=setting.timesheet_suggestions_enabled,
            calendar_enabled=setting.calendar_enabled,
            github_enabled=setting.github_enabled,
            jira_enabled=setting.jira_enabled,
            share_activity_titles_with_manager=setting.share_activity_titles_with_manager,
        )

    def list_department_employees(self, db: Session, department_code: str) -> list[UserSummaryDTO]:
        users = identity_repo.list_users(db, department_code=department_code, is_active=True)
        result: list[UserSummaryDTO] = []
        for user in users:
            summary = self.get_user_summary(db, user.id)
            if summary:
                result.append(summary)
        return result

    def can_view_employee_capacity(
        self,
        db: Session,
        viewer_user_id: str,
        target_employee_id: str,
        target_employee_project_ids: set[str] | None = None,
    ) -> bool:
        """
        Enforces Surge's strict capacity visibility rule:
        Only an employee's own Department Manager OR an elevated Project Manager
        whose active project team includes that employee may view their capacity.
        HR, Leadership, unrelated managers, and standard employees cannot.
        """
        viewer = self.get_user_summary(db, viewer_user_id)
        target = self.get_user_summary(db, target_employee_id)
        if not viewer or not target or not viewer.is_active:
            return False

        # HR explicitly cannot view individual employee capacity
        if viewer.department_code == DepartmentCode.HR.value:
            return False

        # Own Department Manager
        if viewer.role == UserRole.MANAGER.value and viewer.department_code == target.department_code:
            return True

        # Elevated Project Manager whose active project includes the target employee
        if viewer.is_project_manager and target_employee_project_ids:
            pm_project_ids = {s.project_id for s in viewer.active_pm_scopes if s.project_id}
            if pm_project_ids.intersection(target_employee_project_ids):
                return True

        return False


identity_contract = IdentityContract()
