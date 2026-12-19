"""
Public contract facade for modules/identity.

Downstream modules (integrations, timesheets, projects, leave, analytics)
MUST import only from this module instead of touching identity repositories/tables directly.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.modules.identity.models import DepartmentKind, UserRole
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
    jira_site_linked: bool = False
    jira_account_id: str = ""
    github_org_linked: bool = False
    github_username: str = ""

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
        return self.department_code == "it"

    @property
    def is_hr(self) -> bool:
        return self.department_code == "hr"


@dataclass(frozen=True)
class PrivacyFlagsDTO:
    timesheet_suggestions_enabled: bool
    calendar_enabled: bool
    github_enabled: bool
    jira_enabled: bool
    share_activity_titles_with_manager: bool


@dataclass(frozen=True)
class AuditActivityDTO:
    id: str
    event_type: str
    detail: str
    target_user_id: str | None
    metadata_json: dict[str, Any]
    created_at: datetime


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
            jira_site_linked=bool(user.jira_site_linked),
            jira_account_id=user.jira_account_id or "",
            github_org_linked=bool(user.github_org_linked),
            github_username=user.github_username or "",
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

    def list_all_active_users(self, db: Session) -> list[UserSummaryDTO]:
        users = identity_repo.list_users(db, is_active=True)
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

    def get_department_manager(self, db: Session, department_code: str) -> UserSummaryDTO | None:
        users = identity_repo.list_users(
            db,
            department_code=department_code,
            role=UserRole.MANAGER.value,
            is_active=True,
        )
        if not users:
            return None
        return self.get_user_summary(db, users[0].id)

    def list_user_work_audit_logs(
        self,
        db: Session,
        *,
        actor_user_id: str,
        start_dt: datetime,
        end_dt: datetime,
        event_types: list[str],
    ) -> list[AuditActivityDTO]:
        rows = identity_repo.list_user_work_audit_logs(
            db, actor_user_id=actor_user_id, event_types=event_types
        )
        start_utc = start_dt.replace(tzinfo=timezone.utc) if start_dt.tzinfo is None else start_dt.astimezone(timezone.utc)
        end_utc = end_dt.replace(tzinfo=timezone.utc) if end_dt.tzinfo is None else end_dt.astimezone(timezone.utc)
        result: list[AuditActivityDTO] = []
        for r in rows:
            ts = r.created_at
            if ts is None:
                continue
            ts_utc = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
            if start_utc <= ts_utc <= end_utc:
                result.append(
                    AuditActivityDTO(
                        id=r.id,
                        event_type=r.event_type,
                        detail=r.detail or r.event_type,
                        target_user_id=r.target_user_id,
                        metadata_json=dict(r.metadata_json or {}),
                        created_at=ts_utc,
                    )
                )
        return result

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
