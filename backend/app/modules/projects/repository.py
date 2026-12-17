from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.modules.projects.models import (
    Project,
    ProjectMembership,
    ProjectResource,
    ResourceKind,
    ResourceStatus,
)


def normalize_ref(kind: str, ref: str) -> str:
    """Jira keys upper-case, GitHub repos (owner/name) lower-case, everything stripped."""
    ref = ref.strip()
    if kind == ResourceKind.JIRA_PROJECT.value:
        return ref.upper()
    if kind == ResourceKind.GITHUB_REPO.value:
        return ref.lower()
    return ref


def _covers(on_date: date):
    # end_date is inclusive: a member removed on day X is still a member on X.
    return (ProjectMembership.start_date <= on_date) & or_(
        ProjectMembership.end_date.is_(None), ProjectMembership.end_date >= on_date
    )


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

    # ---------- Memberships ----------

    def get_membership(self, db: Session, membership_id: str) -> ProjectMembership | None:
        return db.scalar(select(ProjectMembership).where(ProjectMembership.id == membership_id))

    def list_memberships(self, db: Session, *, project_id: str) -> list[ProjectMembership]:
        stmt = (
            select(ProjectMembership)
            .where(ProjectMembership.project_id == project_id)
            .order_by(ProjectMembership.created_at.asc())
        )
        return list(db.scalars(stmt).all())

    def list_memberships_on(
        self, db: Session, *, user_id: str, on_date: date, project_id: str | None = None
    ) -> list[ProjectMembership]:
        stmt = select(ProjectMembership).where(
            ProjectMembership.user_id == user_id, _covers(on_date)
        )
        if project_id:
            stmt = stmt.where(ProjectMembership.project_id == project_id)
        return list(db.scalars(stmt).all())

    # ---------- Resources ----------

    def get_resource(self, db: Session, resource_id: str) -> ProjectResource | None:
        return db.scalar(select(ProjectResource).where(ProjectResource.id == resource_id))

    def find_resource(
        self, db: Session, *, project_id: str, kind: str, ref: str
    ) -> ProjectResource | None:
        return db.scalar(
            select(ProjectResource).where(
                ProjectResource.project_id == project_id,
                ProjectResource.kind == kind,
                ProjectResource.ref == normalize_ref(kind, ref),
            )
        )

    def list_resources(self, db: Session, *, project_id: str) -> list[ProjectResource]:
        stmt = (
            select(ProjectResource)
            .where(ProjectResource.project_id == project_id)
            .order_by(ProjectResource.created_at.asc())
        )
        return list(db.scalars(stmt).all())

    def list_active_resources_by_ref(
        self, db: Session, *, kind: str, ref: str
    ) -> list[ProjectResource]:
        stmt = select(ProjectResource).where(
            ProjectResource.kind == kind,
            ProjectResource.ref == normalize_ref(kind, ref),
            ProjectResource.status == ResourceStatus.ACTIVE.value,
        )
        return list(db.scalars(stmt).all())


project_repo = ProjectRepository()
