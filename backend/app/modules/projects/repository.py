from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.projects.models import (
    Project,
    ProjectMember,
    ProjectResourceAccessRequest,
    ResourceAccessStatus,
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
                | func.lower(Project.jira_lead_name).like(like)
                | func.lower(Project.github_repo).like(like)
            )
        return list(db.scalars(stmt).all())

    # ---------- Project Members ----------

    def list_members(
        self, db: Session, project_id: str, *, active_only: bool = True
    ) -> list[ProjectMember]:
        stmt = (
            select(ProjectMember)
            .where(ProjectMember.project_id == project_id)
            .order_by(ProjectMember.assigned_at.asc())
        )
        if active_only:
            stmt = stmt.where(ProjectMember.is_active.is_(True))
        return list(db.scalars(stmt).all())

    def get_active_member(self, db: Session, project_id: str, user_id: str) -> ProjectMember | None:
        return db.scalar(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
                ProjectMember.is_active.is_(True),
            )
        )

    def get_member_by_id(self, db: Session, member_id: str) -> ProjectMember | None:
        return db.scalar(select(ProjectMember).where(ProjectMember.id == member_id))

    def list_user_active_project_ids(self, db: Session, user_id: str) -> list[str]:
        stmt = select(ProjectMember.project_id).where(
            ProjectMember.user_id == user_id,
            ProjectMember.is_active.is_(True),
        )
        return list(db.scalars(stmt).all())

    def list_user_active_memberships(self, db: Session, user_id: str) -> list[ProjectMember]:
        stmt = select(ProjectMember).where(
            ProjectMember.user_id == user_id,
            ProjectMember.is_active.is_(True),
        )
        return list(db.scalars(stmt).all())

    # ---------- Resource Access Requests ----------

    def get_resource_request(self, db: Session, request_id: str) -> ProjectResourceAccessRequest | None:
        return db.scalar(
            select(ProjectResourceAccessRequest).where(ProjectResourceAccessRequest.id == request_id)
        )

    def list_resource_requests(
        self,
        db: Session,
        *,
        project_id: str | None = None,
        project_ids: list[str] | None = None,
        target_user_id: str | None = None,
        status: str | None = None,
        provider: str | None = None,
    ) -> list[ProjectResourceAccessRequest]:
        stmt = select(ProjectResourceAccessRequest).order_by(
            ProjectResourceAccessRequest.created_at.desc()
        )
        if project_id:
            stmt = stmt.where(ProjectResourceAccessRequest.project_id == project_id)
        if project_ids is not None:
            if not project_ids:
                return []
            stmt = stmt.where(ProjectResourceAccessRequest.project_id.in_(project_ids))
        if target_user_id:
            stmt = stmt.where(ProjectResourceAccessRequest.target_user_id == target_user_id)
        if status:
            stmt = stmt.where(ProjectResourceAccessRequest.status == status)
        if provider:
            stmt = stmt.where(ProjectResourceAccessRequest.provider == provider)
        return list(db.scalars(stmt).all())

    def find_duplicate_resource_request(
        self,
        db: Session,
        *,
        project_id: str,
        target_user_id: str,
        provider: str,
        resource_identifier: str,
    ) -> ProjectResourceAccessRequest | None:
        norm_res = resource_identifier.strip().lower()
        existing = self.list_resource_requests(
            db, project_id=project_id, target_user_id=target_user_id, provider=provider
        )
        for req in existing:
            if (
                req.status in (ResourceAccessStatus.PENDING.value, ResourceAccessStatus.GRANTED.value)
                and req.resource_identifier.strip().lower() == norm_res
            ):
                return req
        return None


project_repo = ProjectRepository()
