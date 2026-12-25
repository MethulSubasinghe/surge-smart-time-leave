"""
Public contract facade for modules/identity.

Downstream modules (integrations, timesheets, projects, leave, analytics)
MUST import only from this module instead of touching identity repositories/tables directly.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.core.dates import business_date
from app.modules.identity.models import DepartmentCode, DepartmentKind, EmploymentType, UserRole
from app.modules.identity.repository import identity_repo


@dataclass(frozen=True)
class UserSummaryDTO:
    id: str
    email: str
    full_name: str
    role: str
    department_code: str
    department_name: str
    department_kind: str
    employment_type: str
    weekly_capacity_hours: float
    paid_leave_eligible: bool
    manager_id: str | None
    is_active: bool
    contract_end_date: date | None

    @property
    def is_project_manager(self) -> bool:
        return self.role == UserRole.PROJECT_MANAGER.value

    @property
    def is_sector_manager(self) -> bool:
        return self.role == UserRole.MANAGER.value and self.department_kind == DepartmentKind.SECTOR.value

    @property
    def is_leadership(self) -> bool:
        return self.role == UserRole.LEADERSHIP.value and self.department_code == "leadership"

    @property
    def is_it(self) -> bool:
        return self.department_code == DepartmentCode.IT.value

    @property
    def is_hr(self) -> bool:
        return self.department_code == DepartmentCode.HR.value

    @property
    def is_hr_manager(self) -> bool:
        return self.is_hr and self.role == UserRole.MANAGER.value

    @property
    def is_intern(self) -> bool:
        return self.employment_type == EmploymentType.INTERN.value


@dataclass(frozen=True)
class EmployeeDTO:
    """A person for reports, also after they left, with the first and last day they work here."""

    id: str
    email: str
    full_name: str
    department_code: str
    department_name: str
    weekly_capacity_hours: float
    first_day: date
    last_day: date | None  # None = open


@dataclass(frozen=True)
class PrivacyFlagsDTO:
    timesheet_suggestions_enabled: bool
    calendar_enabled: bool
    github_enabled: bool
    jira_enabled: bool


class IdentityContract:
    """Public query & audit facade exposed by modules/identity."""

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
            department_kind=user.department.kind,
            employment_type=user.employment_type,
            weekly_capacity_hours=user.weekly_capacity_hours,
            paid_leave_eligible=user.paid_leave_eligible,
            manager_id=user.manager_id,
            is_active=user.is_active,
            contract_end_date=user.contract_end_date,
        )

    def get_privacy_flags(self, db: Session, user_id: str) -> PrivacyFlagsDTO:
        setting = identity_repo.get_or_create_privacy(db, user_id)
        return PrivacyFlagsDTO(
            timesheet_suggestions_enabled=setting.timesheet_suggestions_enabled,
            calendar_enabled=setting.calendar_enabled,
            github_enabled=setting.github_enabled,
            jira_enabled=setting.jira_enabled,
        )

    def final_approver_id(self, db: Session, employee: UserSummaryDTO) -> str | None:
        """The department manager (sector manager for sector staff); managers have none, so Leadership."""
        if employee.manager_id:
            return employee.manager_id
        leaders = self.list_department_employees(db, "leadership")
        return next((u.id for u in leaders if u.id != employee.id), None)

    def list_employees(self, db: Session, *, department_code: str | None = None) -> list[EmployeeDTO]:
        """Everyone, deactivated people included, in two queries."""
        deactivated = identity_repo.last_deactivations(db)
        result = []
        for user in identity_repo.list_users(db, department_code=department_code):
            last_day = user.contract_end_date
            # shortcut: someone deactivated and reactivated counts as here in between; store periods if that matters.
            if not user.is_active:
                # Only an approved deactivation request switches an account off, in the same commit, so its date is
                # always there; updated_at is only for a row changed by hand in the database.
                left = business_date(deactivated.get(user.id) or user.updated_at)
                last_day = min(last_day or left, left)
            result.append(EmployeeDTO(
                id=user.id, email=user.email, full_name=user.full_name, department_code=user.department.code,
                department_name=user.department.name, weekly_capacity_hours=user.weekly_capacity_hours,
                first_day=user.contract_start_date or business_date(user.created_at), last_day=last_day))
        return result

    def list_department_employees(self, db: Session, department_code: str) -> list[UserSummaryDTO]:
        users = identity_repo.list_users(db, department_code=department_code, is_active=True)
        result: list[UserSummaryDTO] = []
        for user in users:
            summary = self.get_user_summary(db, user.id)
            if summary:
                result.append(summary)
        return result

    def list_sector_project_managers(self, db: Session, department_code: str) -> list[UserSummaryDTO]:
        users = identity_repo.list_users(
            db,
            department_code=department_code,
            role=UserRole.PROJECT_MANAGER.value,
            is_active=True,
        )
        result: list[UserSummaryDTO] = []
        for user in users:
            summary = self.get_user_summary(db, user.id)
            if summary:
                result.append(summary)
        return result

    def session_is_active(self, db: Session, session_id: str, user_id: str) -> bool:
        """The login session (access token `sid`) is not logged out, revoked or expired."""
        return identity_repo.session_is_active(db, session_id, user_id)

    def record_audit_log(
        self,
        db: Session,
        *,
        event_type: str,
        status: str,
        detail: str = "",
        actor_user_id: str | None = None,
        actor_email: str | None = None,
        target_user_id: str | None = None,
        ip_address: str = "",
        user_agent: str = "",
        metadata_json: dict | None = None,
    ) -> None:
        identity_repo.add_audit_log(
            db,
            event_type=event_type,
            status=status,
            detail=detail,
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            target_user_id=target_user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            metadata_json=metadata_json or {},
        )


identity_contract = IdentityContract()
