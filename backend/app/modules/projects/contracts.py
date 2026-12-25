"""
Public contract facade for modules/projects.

Downstream modules (timesheets, integrations, analytics) MUST import only from this
module instead of touching projects repositories/tables directly.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.modules.identity.service import RequestContext
from app.modules.projects.models import (
    AccessRequestStatus,
    AccessRequestType,
    ExternalIdentityStatus,
    Project,
    ProjectMembership,
    ProjectStatus,
)
from app.modules.projects.repository import project_repo
from app.modules.projects.service import last_access_decision, project_service


@dataclass(frozen=True)
class ProjectSummaryDTO:
    id: str
    code: str
    name: str
    department_code: str
    status: str
    project_manager_id: str


@dataclass(frozen=True)
class MembershipDTO:
    id: str
    project_id: str
    user_id: str
    start_date: date
    end_date: date | None
    status: str

    def covers_week(self, week_start: date) -> bool:
        """At least one day of the Saturday-Friday week."""
        return self.start_date <= week_start + timedelta(days=6) and (
            self.end_date is None or self.end_date >= week_start)


@dataclass(frozen=True)
class AllocationDTO:
    project_id: str
    user_id: str
    week_start: date
    hours: Decimal


@dataclass(frozen=True)
class AccessRevocationDTO:
    project_id: str
    kind: str
    ref: str  # normalised
    revoked_at: datetime  # UTC


def _summary(project: Project) -> ProjectSummaryDTO:
    return ProjectSummaryDTO(
        id=project.id,
        code=project.code,
        name=project.name,
        department_code=project.department_code,
        status=project.status,
        project_manager_id=project.project_manager_id,
    )


def _membership(m: ProjectMembership) -> MembershipDTO:
    return MembershipDTO(
        id=m.id,
        project_id=m.project_id,
        user_id=m.user_id,
        start_date=m.start_date,
        end_date=m.end_date,
        status=m.status,
    )


class ProjectsContract:
    def get_project_summary(self, db: Session, project_id: str) -> ProjectSummaryDTO | None:
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            return None
        return _summary(project)

    def list_projects(self, db: Session, *, project_manager_id: str | None = None) -> list[ProjectSummaryDTO]:
        """Whatever their status, closed ones included."""
        return [_summary(p) for p in project_repo.list_projects(db, project_manager_id=project_manager_id)]

    def list_memberships(
        self, db: Session, *, project_ids: Collection[str], start: date, end: date
    ) -> list[MembershipDTO]:
        """Memberships of these projects on at least one day from start to end, ended ones included."""
        rows = project_repo.list_memberships_between(db, project_ids=project_ids, start=start, end=end)
        return [_membership(m) for m in rows]

    def list_active_memberships(
        self, db: Session, *, user_id: str, on_date: date
    ) -> list[MembershipDTO]:
        """Memberships covering on_date (end_date inclusive)."""
        rows = project_repo.list_memberships_on(db, user_id=user_id, on_date=on_date)
        return [_membership(m) for m in rows]

    def is_member(self, db: Session, *, user_id: str, project_id: str, on_date: date) -> bool:
        return bool(
            project_repo.list_memberships_on(
                db, user_id=user_id, on_date=on_date, project_id=project_id
            )
        )

    def list_teammate_ids(self, db: Session, *, user_id: str, start: date, end: date) -> list[str]:
        """Other people who are on an active project with this person at some point from start to end."""
        return project_repo.list_teammate_ids(db, user_id=user_id, start=start, end=end)

    def list_allocations(
        self, db: Session, *, week_start: date, user_id: str | None = None, project_id: str | None = None
    ) -> list[AllocationDTO]:
        """Planned hours for one week, by person and/or project. A missing pair is "not set", not zero."""
        rows = project_repo.list_allocations(db, week_start=week_start, user_id=user_id, project_id=project_id)
        return [
            AllocationDTO(project_id=a.project_id, user_id=a.user_id, week_start=a.week_start, hours=a.hours)
            for a in rows
        ]

    def list_project_allocations(self, db: Session, *, project_id: str, start: date, end: date) -> list[AllocationDTO]:
        """list_allocations for one project and whole weeks, from a Saturday to a Friday: same rule, two queries."""
        members = self.list_memberships(db, project_ids=[project_id], start=start, end=end)
        return [
            AllocationDTO(project_id=a.project_id, user_id=a.user_id, week_start=a.week_start, hours=a.hours)
            for a in project_repo.list_allocations_between(db, project_id=project_id, start=start, end=end)
            if any(m.user_id == a.user_id and m.covers_week(a.week_start) for m in members)
        ]

    def list_planning_manager_ids(self, db: Session, *, week_start: date, user_id: str) -> set[str]:
        """Managers of the active projects with hours planned for this person in the week, but never the person."""
        allocations = self.list_allocations(db, week_start=week_start, user_id=user_id)
        projects = [self.get_project_summary(db, a.project_id) for a in allocations if a.hours > 0]
        return {p.project_manager_id for p in projects if p.status == ProjectStatus.ACTIVE.value} - {user_id}

    def find_projects_for_resource(
        self, db: Session, *, kind: str, ref: str
    ) -> list[ProjectSummaryDTO]:
        """Projects that have an active resource matching (kind, ref); ref is normalised."""
        result: list[ProjectSummaryDTO] = []
        for resource in project_repo.list_resources_by_ref(db, kind=kind, ref=ref):
            project = project_repo.get_by_id(db, resource.project_id)
            if project is not None:
                result.append(_summary(project))
        return result

    def list_revoked_project_ids(
        self, db: Session, *, user_id: str, kind: str, ref: str, at: datetime
    ) -> set[str]:
        """
        Projects whose resource this person had no access to at that (aware) moment: IT's last approved decision
        before it was a revoke. Nobody is listed without one, so people who never had a request are not affected.
        """
        result = set()
        for resource in project_repo.list_resources_by_ref(db, kind=kind, ref=ref, include_retired=True):
            rows = project_repo.list_access_requests(db, resource_id=resource.id, target_user_id=user_id)
            last = last_access_decision(rows, before=at)
            if last is not None and last.type == AccessRequestType.REVOKE.value:
                result.add(resource.project_id)
        return result

    def list_access_revocations(self, db: Session, *, user_id: str) -> list[AccessRevocationDTO]:
        """Every revoke IT approved for this person, also when access was granted again later."""
        result = []
        for r in project_repo.list_access_requests(
            db, target_user_id=user_id, status=AccessRequestStatus.APPROVED.value
        ):
            if r.type == AccessRequestType.REVOKE.value:
                resource, at = project_repo.get_resource(db, r.resource_id), r.reviewed_at
                result.append(AccessRevocationDTO(
                    project_id=r.project_id, kind=resource.kind, ref=resource.ref,
                    revoked_at=at if at.tzinfo else at.replace(tzinfo=timezone.utc),  # naive on SQLite
                ))
        return result

    def find_user_by_external_handle(
        self, db: Session, *, provider: str, handle: str | None = None, email: str | None = None
    ) -> str | None:
        """User id for a linked tool account: by handle first, then by email (None if no match)."""
        if handle:
            identity = project_repo.find_identity_by_handle(db, provider=provider, handle=handle)
            if identity is not None and identity.status == ExternalIdentityStatus.LINKED.value:
                return identity.user_id
        if email:
            identity = project_repo.get_linked_identity_by_email(db, provider=provider, email=email)
            if identity is not None:
                return identity.user_id
        return None

    def get_linked_handle(self, db: Session, *, user_id: str, provider: str) -> str | None:
        identity = project_repo.get_linked_identity(db, user_id=user_id, provider=provider)
        return identity.handle if identity else None

    def link_self_connected_identity(
        self, db: Session, *, user_id: str, provider: str, handle: str, email: str | None, ctx: RequestContext
    ) -> str | None:
        """Link a tool account the person proved they own (OAuth). None if linked, else "taken" / "mismatch"."""
        return project_service.link_self_connected(
            db, user_id=user_id, provider=provider, handle=handle, email=email, ctx=ctx
        )


projects_contract = ProjectsContract()
