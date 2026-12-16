"""
Public contract facade for modules/identity.

Downstream modules (integrations, timesheets, projects, leave, analytics)
MUST import only from this module instead of touching identity repositories/tables directly.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.modules.identity.models import UserRole
from app.modules.identity.repository import identity_repo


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

    @property
    def is_project_manager(self) -> bool:
        return self.role == UserRole.PROJECT_MANAGER.value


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


identity_contract = IdentityContract()
