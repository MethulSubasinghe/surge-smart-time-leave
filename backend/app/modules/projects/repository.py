from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.projects.models import Project


class ProjectRepository:
    """Data-access layer strictly scoped to projects-owned tables."""

    def get_by_id(self, db: Session, project_id: str) -> Project | None:
        return db.scalar(select(Project).where(Project.id == project_id))

    def get_by_code(self, db: Session, code: str) -> Project | None:
        normalized = code.strip().upper()
        return db.scalar(select(Project).where(func.upper(Project.code) == normalized))

    def list_projects(
        self,
        db: Session,
        *,
        department_code: str | None = None,
        status: str | None = None,
        project_manager_id: str | None = None,
        search: str | None = None,
    ) -> list[Project]:
        stmt = select(Project).order_by(Project.created_at.desc())
        if department_code:
            stmt = stmt.where(Project.department_code == department_code)
        if status:
            stmt = stmt.where(Project.status == status)
        if project_manager_id:
            stmt = stmt.where(Project.project_manager_id == project_manager_id)
        if search:
            like = f"%{search.strip().lower()}%"
            stmt = stmt.where(
                func.lower(Project.name).like(like)
                | func.lower(Project.code).like(like)
                | func.lower(Project.client_name).like(like)
            )
        return list(db.scalars(stmt).all())


project_repo = ProjectRepository()
