"""
Public contract facade for modules/projects.

Downstream modules (timesheets, integrations, analytics) MUST import only from this
module instead of touching projects repositories/tables directly.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.modules.projects.models import ProjectStatus
from app.modules.projects.repository import project_repo


@dataclass(frozen=True)
class ProjectSummaryDTO:
    id: str
    code: str
    jira_project_id: str
    name: str
    department_code: str
    status: str
    project_manager_id: str
    github_repo: str = ""


class ProjectsContract:
    def _to_dto(self, p) -> ProjectSummaryDTO:
        return ProjectSummaryDTO(
            id=p.id,
            code=p.code,
            jira_project_id=p.jira_project_id,
            name=p.name,
            department_code=p.department_code,
            status=p.status,
            project_manager_id=p.project_manager_id,
            github_repo=p.github_repo or "",
        )

    def get_project_summary(self, db: Session, project_id: str) -> ProjectSummaryDTO | None:
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            return None
        return self._to_dto(project)

    def list_active_projects(
        self, db: Session, *, department_code: str | None = None
    ) -> list[ProjectSummaryDTO]:
        rows = project_repo.list_projects(
            db, department_code=department_code, status=ProjectStatus.ACTIVE.value
        )
        return [self._to_dto(p) for p in rows]

    def list_user_active_projects(self, db: Session, user_id: str) -> list[ProjectSummaryDTO]:
        """Returns active projects where user is an assigned member or the assigned Project Manager."""
        member_proj_ids = set(project_repo.list_user_active_project_ids(db, user_id))
        active_projects = project_repo.list_projects(db, status=ProjectStatus.ACTIVE.value)
        return [
            self._to_dto(p)
            for p in active_projects
            if p.id in member_proj_ids or p.project_manager_id == user_id
        ]


projects_contract = ProjectsContract()
