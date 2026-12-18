"""
Public contract facade for modules/projects.

Downstream modules (timesheets, leave, analytics) MUST import only from this module
instead of touching projects repositories/tables directly.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.modules.identity.contracts import identity_contract
from app.modules.projects.models import Project, ProjectStatus
from app.modules.projects.repository import project_repo


@dataclass(frozen=True)
class ProjectSummaryDTO:
    id: str
    code: str
    name: str
    department_code: str
    department_name: str
    github_repo: str
    project_manager_id: str
    project_manager_name: str
    project_manager_email: str
    pm_detected: bool
    status: str


def _to_summary(db: Session, project: Project) -> ProjectSummaryDTO:
    pm = identity_contract.get_user_summary(db, project.project_manager_id)
    pm_detected = bool(pm and pm.is_project_manager and pm.is_active)
    return ProjectSummaryDTO(
        id=project.id,
        code=project.code,
        name=project.name,
        department_code=project.department_code,
        department_name=project.department_name,
        github_repo=project.github_repo or "",
        project_manager_id=project.project_manager_id,
        project_manager_name=pm.full_name if pm_detected and pm else "No PM in Jira team",
        project_manager_email=pm.email if pm_detected and pm else "",
        pm_detected=pm_detected,
        status=project.status,
    )


class ProjectsContract:
    def get_project_summary(self, db: Session, project_id: str) -> ProjectSummaryDTO | None:
        proj = project_repo.get_by_id(db, project_id)
        if proj is None:
            return None
        return _to_summary(db, proj)

    def list_user_projects(self, db: Session, user_id: str) -> list[ProjectSummaryDTO]:
        member_proj_ids = set(project_repo.list_user_active_project_ids(db, user_id))
        active = project_repo.list_projects(db, status=ProjectStatus.ACTIVE.value)
        visible = [
            p for p in active if p.id in member_proj_ids or p.project_manager_id == user_id
        ]
        return [_to_summary(db, p) for p in visible]

    def list_active_projects(self, db: Session) -> list[ProjectSummaryDTO]:
        active = project_repo.list_projects(db, status=ProjectStatus.ACTIVE.value)
        return [_to_summary(db, p) for p in active]


projects_contract = ProjectsContract()
