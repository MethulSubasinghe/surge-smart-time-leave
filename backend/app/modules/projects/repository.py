from collections.abc import Collection
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.dates import business_today
from app.modules.projects.models import (
    AccessRequest,
    AccessRequestStatus,
    ExternalIdentity,
    ExternalIdentityStatus,
    ExternalProvider,
    Project,
    ProjectAllocation,
    ProjectMembership,
    ProjectResource,
    ProjectStatus,
    ResourceKind,
    ResourceStatus,
)


def normalize_ref(kind: str, ref: str) -> str:
    """Jira keys upper-case, GitHub repos (owner/name) lower-case without a trailing .git, everything stripped."""
    ref = ref.strip()
    if kind == ResourceKind.JIRA_PROJECT.value:
        return ref.upper()
    if kind == ResourceKind.GITHUB_REPO.value:
        return ref.lower().removesuffix(".git")
    return ref


def normalize_handle(provider: str, handle: str) -> str:
    """GitHub logins are case-insensitive, so lower-case; Jira account IDs kept as given."""
    handle = handle.strip()
    return handle.lstrip("@").lower() if provider == ExternalProvider.GITHUB.value else handle


def _covers(on_date: date):
    # end_date is inclusive: a member removed on day X is still a member on X.
    return (ProjectMembership.start_date <= on_date) & or_(
        ProjectMembership.end_date.is_(None), ProjectMembership.end_date >= on_date
    )


def _overlaps_week(week_start: date):
    return (ProjectMembership.start_date <= week_start + timedelta(days=6)) & or_(
        ProjectMembership.end_date.is_(None), ProjectMembership.end_date >= week_start
    )


class ProjectRepository:
    """Data-access layer strictly scoped to projects-owned tables."""

    def get_by_id(self, db: Session, project_id: str, *, for_update: bool = False) -> Project | None:
        stmt = select(Project).where(Project.id == project_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return db.scalar(stmt)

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

    def list_memberships_between(
        self, db: Session, *, project_ids: Collection[str], start: date, end: date
    ) -> list[ProjectMembership]:
        """Memberships that cover at least one day from start to end."""
        stmt = select(ProjectMembership).where(
            ProjectMembership.project_id.in_(project_ids),
            ProjectMembership.start_date <= end,
            or_(ProjectMembership.end_date.is_(None), ProjectMembership.end_date >= start),
        )
        return list(db.scalars(stmt).all())

    def list_teammate_ids(self, db: Session, *, user_id: str, start: date, end: date) -> list[str]:
        mine, other = aliased(ProjectMembership), aliased(ProjectMembership)
        in_period = lambda m: (m.start_date <= end) & or_(m.end_date.is_(None), m.end_date >= start)
        stmt = (
            select(other.user_id)
            .join(mine, mine.project_id == other.project_id)
            .join(Project, Project.id == other.project_id)
            .where(
                Project.status == ProjectStatus.ACTIVE.value,
                mine.user_id == user_id, other.user_id != user_id, in_period(mine), in_period(other),
            )
            .distinct()
        )
        return list(db.scalars(stmt).all())

    # ---------- Weekly allocations (US33) ----------

    def list_week_member_ids(self, db: Session, *, project_id: str, week_start: date) -> list[str]:
        """People who are members on at least one day of the week, once each."""
        stmt = (
            select(ProjectMembership.user_id)
            .where(ProjectMembership.project_id == project_id, _overlaps_week(week_start))
            .distinct()
        )
        return list(db.scalars(stmt).all())

    def list_allocations(
        self, db: Session, *, week_start: date, user_id: str | None = None, project_id: str | None = None
    ) -> list[ProjectAllocation]:
        """Only for people still members that week: hours planned ahead stop counting when a membership ends."""
        stmt = select(ProjectAllocation).where(
            ProjectAllocation.week_start == week_start,
            select(ProjectMembership.id)
            .where(
                ProjectMembership.project_id == ProjectAllocation.project_id,
                ProjectMembership.user_id == ProjectAllocation.user_id,
                _overlaps_week(week_start),
            )
            .exists(),
        )
        if user_id:
            stmt = stmt.where(ProjectAllocation.user_id == user_id)
        if project_id:
            stmt = stmt.where(ProjectAllocation.project_id == project_id)
        return list(db.scalars(stmt).all())

    def list_allocations_between(
        self, db: Session, *, project_id: str, start: date, end: date
    ) -> list[ProjectAllocation]:
        """Of the weeks that start in this period, also for people who are no longer members."""
        stmt = select(ProjectAllocation).where(
            ProjectAllocation.project_id == project_id, ProjectAllocation.week_start.between(start, end)
        )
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

    # ---------- Access requests ----------

    def get_access_request(self, db: Session, request_id: str) -> AccessRequest | None:
        return db.scalar(select(AccessRequest).where(AccessRequest.id == request_id))

    def list_access_requests(
        self, db: Session, *, project_id: str | None = None, status: str | None = None
    ) -> list[AccessRequest]:
        stmt = select(AccessRequest).order_by(AccessRequest.created_at.asc())
        if project_id:
            stmt = stmt.where(AccessRequest.project_id == project_id)
        if status:
            stmt = stmt.where(AccessRequest.status == status)
        return list(db.scalars(stmt).all())

    def find_open_access_request(
        self, db: Session, *, resource_id: str, target_user_id: str, type: str
    ) -> AccessRequest | None:
        """A pending request, or an approved one that has not expired, of this type for (resource, person)."""
        return db.scalar(
            select(AccessRequest).where(
                AccessRequest.resource_id == resource_id,
                AccessRequest.target_user_id == target_user_id,
                AccessRequest.type == type,
                AccessRequest.status.in_(
                    [AccessRequestStatus.PENDING.value, AccessRequestStatus.APPROVED.value]
                ),
                or_(
                    AccessRequest.status == AccessRequestStatus.PENDING.value,
                    AccessRequest.expires_at.is_(None),
                    AccessRequest.expires_at >= business_today(),
                ),
            )
        )

    # ---------- External identities ----------

    def get_identity(self, db: Session, identity_id: str) -> ExternalIdentity | None:
        return db.get(ExternalIdentity, identity_id)

    def list_identities(self, db: Session, *, user_id: str) -> list[ExternalIdentity]:
        stmt = (
            select(ExternalIdentity)
            .where(ExternalIdentity.user_id == user_id)
            .order_by(ExternalIdentity.provider.asc(), ExternalIdentity.created_at.asc())
        )
        return list(db.scalars(stmt).all())

    def get_linked_identity(
        self, db: Session, *, user_id: str, provider: str
    ) -> ExternalIdentity | None:
        return db.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.user_id == user_id,
                ExternalIdentity.provider == provider,
                ExternalIdentity.status == ExternalIdentityStatus.LINKED.value,
            )
        )

    def find_identity_by_handle(
        self, db: Session, *, provider: str, handle: str
    ) -> ExternalIdentity | None:
        """Any status: (provider, handle) is unique across linked and revoked rows."""
        return db.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.provider == provider,
                ExternalIdentity.handle == normalize_handle(provider, handle),
            )
        )

    def get_linked_identity_by_email(
        self, db: Session, *, provider: str, email: str
    ) -> ExternalIdentity | None:
        """At most one: the service refuses linking an email already linked to another person."""
        return db.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.provider == provider,
                ExternalIdentity.email == email.strip().lower(),
                ExternalIdentity.status == ExternalIdentityStatus.LINKED.value,
            )
        )


project_repo = ProjectRepository()
