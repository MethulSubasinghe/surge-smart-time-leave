import re
from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dates import business_today
from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.projects.models import (
    AccessRequest,
    AccessRequestStatus,
    AccessRequestType,
    ExternalIdentity,
    ExternalIdentityStatus,
    ExternalProvider,
    MembershipStatus,
    Project,
    ProjectAllocation,
    ProjectMembership,
    ProjectResource,
    ProjectStatus,
    ResourceKind,
    ResourceStatus,
    RevokeReason,
)
from app.modules.projects.repository import normalize_handle, normalize_ref, project_repo
from app.modules.projects.schemas import (
    AccessRequestCreateRequest,
    AccessRequestOut,
    AccessRequestReviewRequest,
    AllocationSetRequest,
    ExternalIdentityOut,
    ExternalIdentityUpdateRequest,
    MemberAddRequest,
    MemberAllocationOut,
    MembershipOut,
    MyAllocationOut,
    ProjectAllocationsOut,
    ProjectAssignPMRequest,
    ProjectBriefOut,
    ProjectCloseRequest,
    ProjectCreateRequest,
    ProjectManagerOptionOut,
    ProjectOut,
    ProjectReviewRequest,
    ResourceOut,
    ResourceRegisterRequest,
)

_GITHUB_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*/[a-z0-9_.-]+$")

# Resource kinds whose access needs a tool account; other kinds are access-only.
_PROVIDER_FOR_KIND = {
    ResourceKind.GITHUB_REPO.value: ExternalProvider.GITHUB.value,
    ResourceKind.JIRA_PROJECT.value: ExternalProvider.JIRA.value,
}

_REVOKE_TEXT = {
    RevokeReason.MEMBER_REMOVED: "The person was removed from the project",
    RevokeReason.PROJECT_CLOSED: "The project was closed",
    RevokeReason.CONTRACT_ENDED: "The person's contract ended",
    RevokeReason.ACCESS_EXPIRED: "The access expired",
    RevokeReason.ACCOUNT_DEACTIVATED: "The person's account was deactivated",
}
_NEEDED_AGAIN = "The access is needed again. If it was already removed in the tool, give it back there"
_TOOL_NAMES = {
    ResourceKind.GITHUB_REPO.value: "in GitHub",
    ResourceKind.JIRA_PROJECT.value: "in Jira",
    ResourceKind.SLACK_CHANNEL.value: "in Slack",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def last_access_decision(rows: list[AccessRequest], *, before: datetime | None = None) -> AccessRequest | None:
    """IT's latest approved grant or revoke in one person's requests for one resource, optionally before a moment."""
    decided = [
        r for r in rows
        if r.status == AccessRequestStatus.APPROVED.value and (before is None or _as_utc(r.reviewed_at) < before)
    ]
    return max(decided, key=lambda r: _as_utc(r.reviewed_at), default=None)


def _live_grant(rows: list[AccessRequest]) -> AccessRequest | None:
    """The approved grant that no later approved revoke ended. It may have expired."""
    last = last_access_decision(rows)
    return last if last is not None and last.type == AccessRequestType.GRANT.value else None


class ProjectService:
    """
    Business logic for Manager-initiated Project Creation, Sector PM Assignment,
    and Leadership Confirmation.
    """

    def _get_actor_summary(self, db: Session, user_id: str) -> UserSummaryDTO:
        summary = identity_contract.get_user_summary(db, user_id)
        if summary is None or not summary.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or no longer exists.",
            )
        return summary

    def _deny(
        self,
        db: Session,
        actor: UserSummaryDTO,
        ctx: RequestContext,
        detail: str,
        *,
        target_user_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        identity_contract.record_audit_log(
            db,
            event_type="rbac.denied",
            status="denied",
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata or {},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def _serialize(self, db: Session, project: Project) -> ProjectOut:
        creator = identity_contract.get_user_summary(db, project.created_by_user_id)
        pm = identity_contract.get_user_summary(db, project.project_manager_id)
        reviewer = (
            identity_contract.get_user_summary(db, project.reviewed_by_user_id)
            if project.reviewed_by_user_id
            else None
        )
        now = _utcnow()
        return ProjectOut(
            id=project.id,
            code=project.code,
            name=project.name,
            client_name=project.client_name,
            description=project.description,
            department_code=project.department_code,
            department_name=project.department_name,
            status=ProjectStatus(project.status),
            created_by_user_id=project.created_by_user_id,
            created_by_name=creator.full_name if creator else "Unknown Manager",
            created_by_email=creator.email if creator else "",
            project_manager_id=project.project_manager_id,
            project_manager_name=pm.full_name if pm else "Unassigned PM",
            project_manager_email=pm.email if pm else "",
            reviewed_by_user_id=project.reviewed_by_user_id,
            reviewed_by_name=reviewer.full_name if reviewer else None,
            start_date=project.start_date,
            end_date=project.end_date,
            justification=project.justification,
            review_note=project.review_note or "",
            reviewed_at=_as_utc(project.reviewed_at),
            created_at=_as_utc(project.created_at) or now,
            updated_at=_as_utc(project.updated_at) or now,
        )

    def _validate_sector_pm(
        self,
        db: Session,
        actor: UserSummaryDTO,
        pm_user_id: str,
        ctx: RequestContext,
    ) -> UserSummaryDTO:
        pm = identity_contract.get_user_summary(db, pm_user_id)
        if pm is None or not pm.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected Project Manager account was not found or is inactive.",
            )
        if not pm.is_project_manager:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only users with the 'project_manager' role may be assigned as a Project Manager.",
            )
        if pm.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                f"Managers can only assign Project Managers from their own sector ({actor.department_name}).",
                target_user_id=pm.id,
                metadata={
                    "actor_sector": actor.department_code,
                    "pm_sector": pm.department_code,
                },
            )
        return pm

    # ---------- Sector PM Listing (for Manager Creation / Reassignment Modal) ----------

    def list_sector_pms(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[ProjectManagerOptionOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may retrieve selectable sector Project Managers.",
            )
        pms = identity_contract.list_sector_project_managers(db, actor.department_code)
        return [
            ProjectManagerOptionOut(
                id=pm.id,
                email=pm.email,
                full_name=pm.full_name,
                department_code=pm.department_code,
                department_name=pm.department_name,
                weekly_capacity_hours=pm.weekly_capacity_hours,
            )
            for pm in pms
        ]

    # ---------- Project Listing & Detail ----------

    def list_my_projects(
        self, db: Session, actor_user_id: str, ctx: RequestContext, *, on_date: date | None = None
    ) -> list[ProjectBriefOut]:
        """Projects the actor is a member of on on_date (default today); any signed-in user."""
        actor = self._get_actor_summary(db, actor_user_id)
        day = on_date or business_today()
        project_ids = {
            m.project_id for m in project_repo.list_memberships_on(db, user_id=actor.id, on_date=day)
        }
        projects = [p for p in (project_repo.get_by_id(db, pid) for pid in project_ids) if p]
        return [
            ProjectBriefOut(id=p.id, code=p.code, name=p.name)
            for p in sorted(projects, key=lambda p: p.code)
        ]

    def list_projects(
        self,
        db: Session,
        actor_user_id: str,
        ctx: RequestContext,
        *,
        department_code: str | None = None,
        status_filter: str | None = None,
        search: str | None = None,
    ) -> list[ProjectOut]:
        actor = self._get_actor_summary(db, actor_user_id)

        if actor.is_leadership:
            effective_dept = department_code
            effective_pm_id = None
        elif actor.is_sector_manager:
            if department_code and department_code != actor.department_code:
                self._deny(
                    db,
                    actor,
                    ctx,
                    "Sector Managers can only view projects in their own sector.",
                    metadata={"requested_department": department_code},
                )
            effective_dept = actor.department_code
            effective_pm_id = None
        elif actor.is_project_manager:
            if department_code and department_code != actor.department_code:
                self._deny(
                    db,
                    actor,
                    ctx,
                    "Project Managers can only view projects assigned to them within their sector.",
                    metadata={"requested_department": department_code},
                )
            effective_dept = actor.department_code
            effective_pm_id = actor.id
        else:
            self._deny(
                db,
                actor,
                ctx,
                "Project registry is restricted to Leadership, Sector Managers, and Project Managers.",
            )

        rows = project_repo.list_projects(
            db,
            department_code=effective_dept,
            status=status_filter,
            project_manager_id=effective_pm_id,
            search=search,
        )
        return [self._serialize(db, p) for p in rows]

    def get_project(
        self, db: Session, actor_user_id: str, project_id: str, ctx: RequestContext
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        if actor.is_leadership:
            return self._serialize(db, project)
        if actor.is_sector_manager and project.department_code == actor.department_code:
            return self._serialize(db, project)
        if actor.is_project_manager and project.project_manager_id == actor.id:
            return self._serialize(db, project)

        self._deny(
            db,
            actor,
            ctx,
            "You do not have permission to view this project.",
            metadata={"project_id": project_id, "project_sector": project.department_code},
        )
        raise AssertionError("Unreachable")

    # ---------- Create Project Request (Sector Manager -> Leadership Approval) ----------

    def create_project_request(
        self,
        db: Session,
        actor_user_id: str,
        payload: ProjectCreateRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers (Design, Marketing, Technology, Robotics) may create project requests.",
                metadata={"attempted_code": payload.code},
            )

        normalized_code = payload.code.strip().upper()
        if project_repo.get_by_code(db, normalized_code) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A project with code '{normalized_code}' already exists.",
            )

        if payload.start_date and payload.end_date and payload.end_date < payload.start_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project end date cannot be earlier than start date.",
            )

        pm = self._validate_sector_pm(db, actor, payload.project_manager_id, ctx)

        project = Project(
            code=normalized_code,
            name=payload.name.strip(),
            client_name=payload.client_name.strip(),
            description=payload.description.strip(),
            department_code=actor.department_code,
            department_name=actor.department_name,
            status=ProjectStatus.PENDING_APPROVAL.value,
            created_by_user_id=actor.id,
            project_manager_id=pm.id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            justification=payload.justification.strip(),
        )
        db.add(project)
        db.flush()

        identity_contract.record_audit_log(
            db,
            event_type="project.creation_requested",
            status="success",
            detail=(
                f"{actor.department_name} Manager requested creation of project "
                f"{project.code} ({project.name}) with PM {pm.full_name}; awaiting Leadership confirmation"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=pm.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "department_code": project.department_code,
                "project_manager_id": pm.id,
                "project_manager_email": pm.email,
            },
        )
        db.commit()
        db.refresh(project)

        event_bus.publish(
            DomainEvent(
                name="projects.creation_requested",
                payload={
                    "project_id": project.id,
                    "code": project.code,
                    "department_code": project.department_code,
                    "project_manager_id": pm.id,
                },
                db=db,
            )
        )
        return self._serialize(db, project)

    # ---------- Confirm / Reject Project Creation (Leadership Only) ----------

    def review_project(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectReviewRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_leadership:
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership may confirm or reject project creation requests.",
                metadata={"project_id": project_id, "decision": payload.decision},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        if project.status != ProjectStatus.PENDING_APPROVAL.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This project request is already '{project.status}' and cannot be reviewed again.",
            )

        note = payload.review_note.strip()
        now = _utcnow()

        if payload.decision == "reject":
            if len(note) < 3:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A review note (min 3 characters) is required when rejecting a project request.",
                )
            project.status = ProjectStatus.REJECTED.value
            project.reviewed_by_user_id = actor.id
            project.review_note = note
            project.reviewed_at = now
            identity_contract.record_audit_log(
                db,
                event_type="project.rejected",
                status="success",
                detail=f"Leadership rejected project {project.code} ({project.name}): {note}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=project.created_by_user_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "project_id": project.id,
                    "project_code": project.code,
                    "department_code": project.department_code,
                    "review_note": note,
                },
            )
            db.commit()
            db.refresh(project)
            event_bus.publish(
                DomainEvent(
                    name="projects.project_rejected",
                    payload={
                        "project_id": project.id,
                        "code": project.code,
                        "created_by_user_id": project.created_by_user_id,
                        "review_note": note,
                    },
                    db=db,
                )
            )
            return self._serialize(db, project)

        # Decision == "approve": verify assigned PM is still an active PM in that sector
        pm = identity_contract.get_user_summary(db, project.project_manager_id)
        if pm is None or not pm.is_active or not pm.is_project_manager or pm.department_code != project.department_code:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Assigned Project Manager is no longer active in this sector. Ask the Sector Manager to reassign a PM first.",
            )

        project.status = ProjectStatus.ACTIVE.value
        project.reviewed_by_user_id = actor.id
        project.review_note = note or "Confirmed and approved by Leadership"
        project.reviewed_at = now

        identity_contract.record_audit_log(
            db,
            event_type="project.approved",
            status="success",
            detail=(
                f"Leadership confirmed project creation for {project.code} ({project.name}) "
                f"in {project.department_name} with PM {pm.full_name}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=project.project_manager_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "department_code": project.department_code,
                "project_manager_id": pm.id,
                "review_note": project.review_note,
            },
        )
        db.commit()
        db.refresh(project)

        event_bus.publish(
            DomainEvent(
                name="projects.project_approved",
                payload={
                    "project_id": project.id,
                    "code": project.code,
                    "department_code": project.department_code,
                    "project_manager_id": project.project_manager_id,
                    "created_by_user_id": project.created_by_user_id,
                },
                db=db,
            )
        )
        return self._serialize(db, project)

    # ---------- Reassign PM (Sector Manager Only, Same Sector) ----------

    def reassign_project_manager(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectAssignPMRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may assign or reassign a Project Manager.",
                metadata={"project_id": project_id},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        if project.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                "Sector Managers can only manage projects in their own sector.",
                metadata={"project_id": project_id, "project_sector": project.department_code},
            )

        if project.status not in (ProjectStatus.PENDING_APPROVAL.value, ProjectStatus.ACTIVE.value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot reassign PM on a '{project.status}' project.",
            )

        new_pm = self._validate_sector_pm(db, actor, payload.project_manager_id, ctx)
        previous_pm_id = project.project_manager_id
        project.project_manager_id = new_pm.id

        identity_contract.record_audit_log(
            db,
            event_type="project.pm_reassigned",
            status="success",
            detail=f"Reassigned PM on {project.code} to {new_pm.full_name}: {payload.reason.strip()}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=new_pm.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "previous_pm_id": previous_pm_id,
                "new_pm_id": new_pm.id,
                "reason": payload.reason.strip(),
            },
        )
        db.commit()
        db.refresh(project)

        event_bus.publish(
            DomainEvent(
                name="projects.pm_reassigned",
                payload={"project_id": project.id, "old_pm_id": previous_pm_id, "new_pm_id": new_pm.id},
                db=db,
            )
        )
        return self._serialize(db, project)

    # ---------- Cancel Pending Project Request (Sector Manager Only) ----------

    def cancel_project_request(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may cancel pending project creation requests.",
                metadata={"project_id": project_id},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        if project.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                "Sector Managers can only cancel project requests in their own sector.",
                metadata={"project_id": project_id, "project_sector": project.department_code},
            )

        if project.status != ProjectStatus.PENDING_APPROVAL.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only pending project requests can be cancelled.",
            )

        project.status = ProjectStatus.CANCELLED.value
        project.reviewed_at = _utcnow()
        identity_contract.record_audit_log(
            db,
            event_type="project.cancelled",
            status="success",
            detail=f"{actor.department_name} Manager cancelled pending project request {project.code}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"project_id": project.id, "project_code": project.code},
        )
        db.commit()
        db.refresh(project)
        return self._serialize(db, project)

    # ---------- Close an Active Project (Sector Manager) ----------

    def close_project(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectCloseRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id, for_update=True)
        self._require_sector_manager_of(db, actor, project, ctx)  # US21: the sector manager closes, not Leadership
        if project.status != ProjectStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Only an active project can be closed; this one is '{project.status}'.",
            )
        reason = payload.reason.strip()
        if len(reason) < 3:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A reason (min 3 characters) is required.")

        today = business_today()
        project.status = ProjectStatus.CLOSED.value
        # Memberships end today (end_date is inclusive), so time can still be logged for today but not after.
        ended = [m for m in project_repo.list_memberships(db, project_id=project.id) if m.status == MembershipStatus.ACTIVE.value]
        for m in ended:
            m.end_date, m.status = today, MembershipStatus.ENDED.value
            identity_contract.record_audit_log(
                db,
                event_type="project.member_removed",
                status="success",
                detail=f"Ended membership on project {project.code} as of {today} (project closed)",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=m.user_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "project_id": project.id,
                    "project_code": project.code,
                    "membership_id": m.id,
                    "end_date": today.isoformat(),
                },
            )
        raised, cancelled = self._sync_access(db, project, actor, ctx)
        identity_contract.record_audit_log(
            db,
            event_type="project.closed",
            status="success",
            detail=f"Closed project {project.code} ({project.name}): {reason}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "reason": reason,
                "ended_membership_ids": [m.id for m in ended],
                "cancelled_access_request_ids": [r.id for r in cancelled],
                "revoke_request_ids": [r.id for r in raised],
            },
        )
        db.commit()
        self._publish_revokes(db, raised)
        db.refresh(project)
        return self._serialize(db, project)

    # ---------- Members & Resources (US21, US29) ----------

    def _load_project(self, db: Session, project_id: str, *, for_update: bool = False) -> Project:
        project = project_repo.get_by_id(db, project_id, for_update=for_update)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        return project

    def _require_active(self, project: Project, action: str) -> None:
        if project.status != ProjectStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot {action} on a '{project.status}' project; it must be active.",
            )

    def _require_view(
        self, db: Session, actor: UserSummaryDTO, project: Project, ctx: RequestContext
    ) -> None:
        if (
            actor.is_leadership
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or project.project_manager_id == actor.id
            or project_repo.list_memberships_on(
                db, user_id=actor.id, on_date=business_today(), project_id=project.id
            )
        ):
            return
        self._deny(
            db,
            actor,
            ctx,
            "Only Leadership, the sector Manager, the project's PM and its members may view this project's team and resources.",
            metadata={"project_id": project.id},
        )

    def _serialize_membership(self, db: Session, m: ProjectMembership) -> MembershipOut:
        user = identity_contract.get_user_summary(db, m.user_id)
        return MembershipOut(
            id=m.id,
            project_id=m.project_id,
            user_id=m.user_id,
            user_name=user.full_name if user else "Unknown User",
            user_email=user.email if user else "",
            start_date=m.start_date,
            end_date=m.end_date,
            status=MembershipStatus(m.status),
            created_by_user_id=m.created_by_user_id,
            created_at=_as_utc(m.created_at) or _utcnow(),
        )

    def _serialize_resource(self, r: ProjectResource) -> ResourceOut:
        return ResourceOut(
            id=r.id,
            project_id=r.project_id,
            kind=ResourceKind(r.kind),
            ref=r.ref,
            status=ResourceStatus(r.status),
            created_by_user_id=r.created_by_user_id,
            created_at=_as_utc(r.created_at) or _utcnow(),
        )

    def _require_sector_manager_of(
        self, db: Session, actor: UserSummaryDTO, project: Project, ctx: RequestContext
    ) -> None:
        if not actor.is_sector_manager or actor.department_code != project.department_code:
            self._deny(
                db,
                actor,
                ctx,
                "Only the Sector Manager of this project's sector may change its members or close it.",
                metadata={"project_id": project.id, "project_sector": project.department_code},
            )

    def _require_project_pm(
        self,
        db: Session,
        actor: UserSummaryDTO,
        project: Project,
        ctx: RequestContext,
        action: str = "register or retire its resources",
    ) -> None:
        if project.project_manager_id != actor.id:
            self._deny(
                db,
                actor,
                ctx,
                f"Only this project's Project Manager may {action}.",
                metadata={"project_id": project.id},
            )

    def list_members(
        self, db: Session, actor_user_id: str, project_id: str, ctx: RequestContext
    ) -> list[MembershipOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        self._require_view(db, actor, project, ctx)
        return [
            self._serialize_membership(db, m)
            for m in project_repo.list_memberships(db, project_id=project.id)
        ]

    def add_member(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: MemberAddRequest,
        ctx: RequestContext,
    ) -> MembershipOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id, for_update=True)
        self._require_sector_manager_of(db, actor, project, ctx)
        self._require_active(project, "add members")

        member = identity_contract.get_user_summary(db, payload.user_id)
        if member is None or not member.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected employee was not found or is inactive.",
            )
        if member.department_code != project.department_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Members must belong to the project's sector ({project.department_name}).",
            )
        today = business_today()
        covering = project_repo.list_memberships_on(db, user_id=member.id, on_date=today, project_id=project.id)
        if any(m.status == MembershipStatus.ACTIVE.value for m in covering):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{member.full_name} is already a member of {project.code} today.",
            )
        if covering:  # removed today: reopen it, because a second row would list the project twice for today
            membership = covering[0]
            membership.status, membership.end_date = MembershipStatus.ACTIVE.value, None
        else:
            membership = ProjectMembership(
                project_id=project.id,
                user_id=member.id,
                start_date=today,
                status=MembershipStatus.ACTIVE.value,
                created_by_user_id=actor.id,
            )
            db.add(membership)
        db.flush()
        identity_contract.record_audit_log(
            db,
            event_type="project.member_added",
            status="success",
            detail=f"Added {member.full_name} to project {project.code} from {today}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=member.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "membership_id": membership.id,
                "start_date": membership.start_date.isoformat(),
            },
        )
        # Back before IT acted: the waiting revoke is cancelled. Back with an access that expired: one is raised.
        raised, _ = self._sync_access(db, project, actor, ctx, user_id=member.id)
        db.commit()
        self._publish_revokes(db, raised)
        db.refresh(membership)
        return self._serialize_membership(db, membership)

    def remove_member(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        membership_id: str,
        ctx: RequestContext,
    ) -> MembershipOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id, for_update=True)
        self._require_sector_manager_of(db, actor, project, ctx)
        self._require_active(project, "remove members")

        membership = project_repo.get_membership(db, membership_id)
        if membership is None or membership.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found.")
        if membership.status != MembershipStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="This membership has already ended."
            )

        membership.end_date = business_today()
        membership.status = MembershipStatus.ENDED.value
        identity_contract.record_audit_log(
            db,
            event_type="project.member_removed",
            status="success",
            detail=f"Ended membership on project {project.code} as of {membership.end_date}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=membership.user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "membership_id": membership.id,
                "end_date": membership.end_date.isoformat(),
            },
        )
        raised, _ = self._sync_access(db, project, actor, ctx, user_id=membership.user_id)
        db.commit()
        self._publish_revokes(db, raised)
        db.refresh(membership)
        return self._serialize_membership(db, membership)

    # ---------- Weekly allocations (US33) ----------

    def _require_saturday(self, week_start: date) -> None:
        if week_start.weekday() != 5:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="week_start must be a Saturday (weeks run Saturday to Friday).",
            )

    def _allocations_out(self, db: Session, project: Project, week_start: date) -> ProjectAllocationsOut:
        hours = {
            a.user_id: a.hours
            for a in project_repo.list_allocations(db, week_start=week_start, project_id=project.id)
        }
        members = []
        for user_id in project_repo.list_week_member_ids(db, project_id=project.id, week_start=week_start):
            user = identity_contract.get_user_summary(db, user_id)
            total = sum(a.hours for a in project_repo.list_allocations(db, week_start=week_start, user_id=user_id))
            members.append(
                MemberAllocationOut(
                    user_id=user_id,
                    user_name=user.full_name if user else "Unknown User",
                    hours=hours.get(user_id),
                    weekly_capacity_hours=user.weekly_capacity_hours if user else 0,
                    total_allocated_hours=total,
                )
            )
        members.sort(key=lambda m: (m.user_name, m.user_id))
        return ProjectAllocationsOut(project_id=project.id, week_start=week_start, members=members)

    def list_project_allocations(
        self, db: Session, actor_user_id: str, project_id: str, week_start: date, ctx: RequestContext
    ) -> ProjectAllocationsOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        # Narrower than _require_view: members must not see each other's planned hours.
        if not (
            actor.is_leadership
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or project.project_manager_id == actor.id
        ):
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, the sector Manager and the project's PM may view its allocations.",
                metadata={"project_id": project.id},
            )
        self._require_saturday(week_start)
        return self._allocations_out(db, project, week_start)

    def set_allocations(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        week_start: date,
        payload: list[AllocationSetRequest],
        ctx: RequestContext,
    ) -> ProjectAllocationsOut:
        """All or nothing: every item is checked before the first one is written."""
        actor = self._get_actor_summary(db, actor_user_id)
        # Locked: two saves at once would otherwise both insert the same person's row.
        project = self._load_project(db, project_id, for_update=True)
        self._require_project_pm(db, actor, project, ctx, "set its allocations")
        self._require_active(project, "set allocations")
        self._require_saturday(week_start)
        user_ids = {item.user_id for item in payload}
        if len(user_ids) != len(payload):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Each person may appear only once."
            )
        if user_ids - set(project_repo.list_week_member_ids(db, project_id=project.id, week_start=week_start)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Everyone must be a member of {project.code} in the week of {week_start.isoformat()}.",
            )

        existing = {
            a.user_id: a for a in project_repo.list_allocations(db, week_start=week_start, project_id=project.id)
        }
        for item in payload:
            row = existing.get(item.user_id)
            old = row.hours if row else None
            if item.hours == old:
                continue
            if item.hours is None:
                db.delete(row)
            elif row:
                row.hours, row.set_by_user_id = item.hours, actor.id
            else:
                db.add(
                    ProjectAllocation(
                        project_id=project.id,
                        user_id=item.user_id,
                        week_start=week_start,
                        hours=item.hours,
                        set_by_user_id=actor.id,
                    )
                )
            old_hours, new_hours = (None if h is None else float(h) for h in (old, item.hours))
            before, after = ("not set" if h is None else f"{h:g}h" for h in (old_hours, new_hours))
            identity_contract.record_audit_log(
                db,
                event_type="project.allocation_changed",
                status="success",
                detail=f"Allocation on {project.code} for the week of {week_start.isoformat()}: {before} -> {after}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=item.user_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "project_id": project.id,
                    "project_code": project.code,
                    "week_start": week_start.isoformat(),
                    "old_hours": old_hours,
                    "new_hours": new_hours,
                },
            )
        db.commit()
        return self._allocations_out(db, project, week_start)

    def list_my_allocations(self, db: Session, actor_user_id: str, week_start: date) -> list[MyAllocationOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        self._require_saturday(week_start)
        result = []
        for a in project_repo.list_allocations(db, week_start=week_start, user_id=actor.id):
            project = project_repo.get_by_id(db, a.project_id)
            result.append(
                MyAllocationOut(
                    project_id=project.id, project_code=project.code, project_name=project.name, hours=a.hours
                )
            )
        return sorted(result, key=lambda a: a.project_code)

    def list_resources(
        self, db: Session, actor_user_id: str, project_id: str, ctx: RequestContext
    ) -> list[ResourceOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        self._require_view(db, actor, project, ctx)
        return [self._serialize_resource(r) for r in project_repo.list_resources(db, project_id=project.id)]

    def register_resource(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ResourceRegisterRequest,
        ctx: RequestContext,
    ) -> ResourceOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        self._require_project_pm(db, actor, project, ctx)
        self._require_active(project, "register resources")

        kind = payload.kind.value
        ref = normalize_ref(kind, payload.ref)
        if not ref:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Resource reference is required.")
        if kind == ResourceKind.GITHUB_REPO.value and not _GITHUB_REPO_RE.match(ref):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="GitHub repositories must be given as 'owner/name'.",
            )
        resource = project_repo.find_resource(db, project_id=project.id, kind=kind, ref=ref)
        if resource is not None and resource.status == ResourceStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{kind} '{ref}' is already registered on {project.code}.",
            )

        if resource is None:
            resource = ProjectResource(
                project_id=project.id,
                kind=kind,
                ref=ref,
                status=ResourceStatus.ACTIVE.value,
                created_by_user_id=actor.id,
            )
            db.add(resource)
            db.flush()
        else:
            # Retired row: reactivate it, since (project, kind, ref) is unique.
            resource.status = ResourceStatus.ACTIVE.value
        identity_contract.record_audit_log(
            db,
            event_type="project.resource_registered",
            status="success",
            detail=f"Registered {kind} '{ref}' on project {project.code}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "resource_id": resource.id,
                "kind": kind,
                "ref": ref,
            },
        )
        db.commit()
        db.refresh(resource)
        return self._serialize_resource(resource)

    def retire_resource(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        resource_id: str,
        ctx: RequestContext,
    ) -> ResourceOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        self._require_project_pm(db, actor, project, ctx)
        self._require_active(project, "retire resources")

        resource = project_repo.get_resource(db, resource_id)
        if resource is None or resource.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found.")
        if resource.status != ResourceStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="This resource is already retired."
            )

        resource.status = ResourceStatus.RETIRED.value
        identity_contract.record_audit_log(
            db,
            event_type="project.resource_retired",
            status="success",
            detail=f"Retired {resource.kind} '{resource.ref}' on project {project.code}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "resource_id": resource.id,
                "kind": resource.kind,
                "ref": resource.ref,
            },
        )
        db.commit()
        db.refresh(resource)
        return self._serialize_resource(resource)

    # ---------- Access requests (US30) ----------

    def _serialize_access_request(
        self, db: Session, r: AccessRequest, manual_step: str | None = None
    ) -> AccessRequestOut:
        # shortcut: N+1 lookups per row, batch when the queue grows past a few hundred
        project = project_repo.get_by_id(db, r.project_id)
        resource = project_repo.get_resource(db, r.resource_id)
        target = identity_contract.get_user_summary(db, r.target_user_id)
        requester = identity_contract.get_user_summary(db, r.requested_by_user_id)
        provider = _PROVIDER_FOR_KIND.get(resource.kind)
        revoke = RevokeReason(r.reason) if r.type == AccessRequestType.REVOKE.value else None
        return AccessRequestOut(
            id=r.id,
            type=AccessRequestType(r.type),
            status=AccessRequestStatus(r.status),
            project_id=r.project_id,
            project_code=project.code if project else "",
            resource_id=r.resource_id,
            resource_kind=ResourceKind(resource.kind),
            resource_ref=resource.ref,
            target_user_id=r.target_user_id,
            target_user_name=target.full_name if target else "Unknown User",
            requested_by_user_id=None if revoke else r.requested_by_user_id,
            requested_by_name="System" if revoke else requester.full_name if requester else "Unknown User",
            reviewed_by_user_id=r.reviewed_by_user_id,
            reason=_REVOKE_TEXT[revoke] if revoke else r.reason,
            revoke_reason=revoke,
            manual_step=manual_step,
            review_note=r.review_note,
            expires_at=r.expires_at,
            created_at=_as_utc(r.created_at) or _utcnow(),
            reviewed_at=_as_utc(r.reviewed_at),
            account_linked=provider is None
            or revoke is not None
            or project_repo.get_linked_identity(db, user_id=r.target_user_id, provider=provider) is not None
            or (r.status == AccessRequestStatus.APPROVED.value and _live_grant(self._access_history(db, r)) is not r),
        )

    # ---------- Revokes (US31) ----------

    def _manual_steps(self, db: Session, rows: list[AccessRequest]) -> dict[str, str]:
        """What IT does in the tool for each pending revoke, by request id."""
        revokes = [
            (r, project_repo.get_resource(db, r.resource_id)) for r in rows
            if r.type == AccessRequestType.REVOKE.value and r.status == AccessRequestStatus.PENDING.value
        ]
        same_ref = project_repo.list_active_resources_with_refs(db, {res.ref for _, res in revokes}) if revokes else []
        steps = {}
        for r, resource in revokes:
            code = project_repo.get_by_id(db, r.project_id).code
            where = _TOOL_NAMES.get(resource.kind, "where it was given")
            needed_by = sorted(
                project_repo.get_by_id(db, other.project_id).code for other in same_ref
                if (other.kind, other.ref) == (resource.kind, resource.ref) and other.project_id != r.project_id
                and self._still_needs(db, other, r.target_user_id)
            )
            steps[r.id] = (
                f"Do not remove this access {where}: the person still needs it for {', '.join(needed_by)}. "
                f"Approving only records the end for {code} and stops matching new activity to {code}."
            ) if needed_by else (
                f"Remove this access yourself {where}, then approve. "
                "This app records it and stops matching new activity to the project, but changes nothing in the tool."
            )
        return steps

    def _still_needs(self, db: Session, resource: ProjectResource, user_id: str) -> bool:
        """
        Also true for a member who never had a request here: many got their access before requests existed,
        and wrongly removing it is worse than asking IT to check.
        """
        last = last_access_decision(
            project_repo.list_access_requests(db, resource_id=resource.id, target_user_id=user_id)
        )
        if last is not None and last.type == AccessRequestType.REVOKE.value:
            return False
        project = project_repo.get_by_id(db, resource.project_id)
        return self._end_reason(db, project, user_id, last.expires_at if last else None) is None

    def _access_history(self, db: Session, request: AccessRequest) -> list[AccessRequest]:
        return project_repo.list_access_requests(
            db, resource_id=request.resource_id, target_user_id=request.target_user_id
        )

    def _end_reason(
        self, db: Session, project: Project, user_id: str, expires_at: date | None
    ) -> RevokeReason | None:
        """Why this person should not have access to the project's resources now, or None when they should."""
        today = business_today()
        person = identity_contract.get_user_summary(db, user_id)
        if person is None or not person.is_active:
            return RevokeReason.ACCOUNT_DEACTIVATED
        if project.status == ProjectStatus.CLOSED.value:
            return RevokeReason.PROJECT_CLOSED
        # By status too: someone removed today is still a member today for their timesheet, but not for access.
        if not any(
            m.status == MembershipStatus.ACTIVE.value
            for m in project_repo.list_memberships_on(db, user_id=user_id, on_date=today, project_id=project.id)
        ):
            return RevokeReason.MEMBER_REMOVED
        if person.contract_end_date and person.contract_end_date < today:
            return RevokeReason.CONTRACT_ENDED
        if expires_at and expires_at < today:
            return RevokeReason.ACCESS_EXPIRED
        return None

    def _access_changes(
        self, db: Session, *, project_id: str | None = None, user_id: str | None = None
    ) -> tuple[list[tuple[AccessRequest, RevokeReason]], list[tuple[AccessRequest, str]]]:
        """(live grants that need a revoke, with the reason; pending requests to cancel, with the reason)."""
        # shortcut: reads every request with a few lookups per person and resource, batch past a few hundred
        pairs: dict[tuple[str, str], list[AccessRequest]] = {}
        for r in project_repo.list_access_requests(db, project_id=project_id, target_user_id=user_id):
            pairs.setdefault((r.resource_id, r.target_user_id), []).append(r)
        to_revoke, to_cancel = [], []
        for rows in pairs.values():
            project = project_repo.get_by_id(db, rows[0].project_id)
            pending = [r for r in rows if r.status == AccessRequestStatus.PENDING.value]
            revoke = next((r for r in pending if r.type == AccessRequestType.REVOKE.value), None)
            grant = _live_grant(rows)
            reason = self._end_reason(db, project, grant.target_user_id, grant.expires_at) if grant else None
            if reason and revoke is None:
                to_revoke.append((grant, reason))
            if revoke is not None and reason is None:
                to_cancel.append((revoke, _NEEDED_AGAIN))
            for r in pending:
                if r is not revoke and (ended := self._end_reason(db, project, r.target_user_id, r.expires_at)):
                    to_cancel.append((r, _REVOKE_TEXT[ended]))
        return to_revoke, to_cancel

    def _sync_access(
        self,
        db: Session,
        project: Project,
        actor: UserSummaryDTO | None,  # None = the system
        ctx: RequestContext,
        *,
        user_id: str | None = None,
    ) -> tuple[list[AccessRequest], list[AccessRequest]]:
        """
        Make the project's requests follow who still needs access: (revokes raised, requests cancelled).
        The caller holds the lock on the project row and commits. Running it twice changes nothing.
        """
        db.flush()  # sessions do not autoflush
        to_revoke, to_cancel = self._access_changes(db, project_id=project.id, user_id=user_id)
        raised = []
        for grant, reason in to_revoke:
            revoke = AccessRequest(
                type=AccessRequestType.REVOKE.value,
                status=AccessRequestStatus.PENDING.value,
                project_id=project.id,
                resource_id=grant.resource_id,
                target_user_id=grant.target_user_id,
                requested_by_user_id=project.project_manager_id,
                reason=reason.value,
                expires_at=grant.expires_at,
            )
            db.add(revoke)
            db.flush()
            raised.append(revoke)
            self._audit_access(
                db, actor, ctx, "access_request.revoke_raised", revoke,
                f"Revoke needed on {project.code}: {_REVOKE_TEXT[reason]}",
                {"revoke_reason": reason.value, "grant_request_id": grant.id},
            )
        for request, why in to_cancel:
            request.status, request.reviewed_at = AccessRequestStatus.CANCELLED.value, _utcnow()
            request.reviewed_by_user_id, request.review_note = actor.id if actor else None, why
            self._audit_access(
                db, actor, ctx, "access_request.cancelled", request,
                f"Cancelled pending {request.type} on {project.code}: {why}", {"reason": why},
            )
        db.flush()
        return raised, [r for r, _ in to_cancel]

    def _audit_access(
        self, db: Session, actor: UserSummaryDTO | None, ctx: RequestContext, event_type: str, request: AccessRequest,
        detail: str, metadata: dict,
    ) -> None:
        identity_contract.record_audit_log(
            db,
            event_type=event_type,
            status="success",
            detail=detail,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            target_user_id=request.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "access_request_id": request.id,
                "project_id": request.project_id,
                "resource_id": request.resource_id,
                "type": request.type,
                **metadata,
            },
        )

    def _publish_revokes(self, db: Session, raised: list[AccessRequest]) -> None:
        """One event for all revokes of one project raised together, so closing it is one message for IT."""
        if raised:
            event_bus.publish(
                DomainEvent(
                    name="projects.revokes_raised",
                    payload={
                        "access_request_id": raised[0].id,
                        "project_id": raised[0].project_id,
                        "count": len(raised),
                    },
                    db=db,
                )
            )

    def do_due_access_work(self, db: Session, *, user_id: str | None = None) -> None:
        """
        Raise and cancel what the calendar, HR or a lost event made due (D8). Two people may do this at once:
        each project is locked and checked again before anything is added.
        """
        due = {r.project_id for changes in self._access_changes(db, user_id=user_id) for r, _ in changes}
        for project_id in sorted(due):
            db.commit()  # forget what was read before the lock
            project = self._load_project(db, project_id, for_update=True)
            raised, _ = self._sync_access(db, project, None, RequestContext(), user_id=user_id)
            db.commit()
            self._publish_revokes(db, raised)

    def create_access_request(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: AccessRequestCreateRequest,
        ctx: RequestContext,
    ) -> AccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id, for_update=True)  # two same requests at once: one waits
        if project.project_manager_id != actor.id:
            self._deny(
                db,
                actor,
                ctx,
                "Only this project's Project Manager may request access for its members.",
                metadata={"project_id": project.id},
            )
        self._require_active(project, "request access")

        resource = project_repo.get_resource(db, payload.resource_id)
        if resource is None or resource.project_id != project.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found.")
        if resource.status != ResourceStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="This resource is retired."
            )
        target = identity_contract.get_user_summary(db, payload.target_user_id)
        if target is None or not target.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected employee was not found or is inactive.",
            )
        if ended := self._end_reason(db, project, target.id, target.contract_end_date):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{target.full_name}'s contract has ended."
                if ended is RevokeReason.CONTRACT_ENDED
                else f"{target.full_name} is not an active member of {project.code}.",
            )
        history = project_repo.list_access_requests(db, resource_id=resource.id, target_user_id=target.id)
        grant = _live_grant(history)
        if (grant and (grant.expires_at is None or grant.expires_at >= business_today())) or any(
            r.type == AccessRequestType.GRANT.value and r.status == AccessRequestStatus.PENDING.value for r in history
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A pending or approved grant request already exists for {target.full_name} on {resource.ref}.",
            )

        request = AccessRequest(
            type=AccessRequestType.GRANT.value,
            status=AccessRequestStatus.PENDING.value,
            project_id=project.id,
            resource_id=resource.id,
            target_user_id=target.id,
            requested_by_user_id=actor.id,
            reason=payload.reason.strip(),
            expires_at=target.contract_end_date,
        )
        db.add(request)
        db.flush()
        identity_contract.record_audit_log(
            db,
            event_type="access_request.created",
            status="success",
            detail=f"Requested {request.type} of {resource.kind} '{resource.ref}' for {target.full_name} on {project.code}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "access_request_id": request.id,
                "project_id": project.id,
                "resource_id": resource.id,
                "type": request.type,
                "expires_at": request.expires_at.isoformat() if request.expires_at else None,
            },
        )
        db.commit()
        db.refresh(request)

        event_bus.publish(
            DomainEvent(
                name="projects.access_requested",
                payload={
                    "access_request_id": request.id,
                    "project_id": request.project_id,
                    "resource_kind": resource.kind,
                    "resource_ref": resource.ref,
                    "target_user_id": request.target_user_id,
                    "requested_by_user_id": request.requested_by_user_id,
                },
                db=db,
            )
        )
        return self._serialize_access_request(db, request)

    def list_project_access_requests(
        self, db: Session, actor_user_id: str, project_id: str, ctx: RequestContext
    ) -> list[AccessRequestOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._load_project(db, project_id)
        if not (
            actor.is_leadership
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or project.project_manager_id == actor.id
        ):
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, the sector Manager and the project's PM may view its access requests.",
                metadata={"project_id": project.id},
            )
        return [
            self._serialize_access_request(db, r)
            for r in project_repo.list_access_requests(db, project_id=project.id)
        ]

    def list_access_queue(
        self,
        db: Session,
        actor_user_id: str,
        ctx: RequestContext,
        *,
        status_filter: AccessRequestStatus | None = None,
    ) -> list[AccessRequestOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(db, actor, ctx, "Only IT may view the access request queue.")
        self.do_due_access_work(db)
        rows = project_repo.list_access_requests(
            db, status=status_filter.value if status_filter else None
        )
        steps = self._manual_steps(db, rows)
        return [self._serialize_access_request(db, r, steps.get(r.id)) for r in rows]

    def review_access_request(
        self,
        db: Session,
        actor_user_id: str,
        request_id: str,
        payload: AccessRequestReviewRequest,
        ctx: RequestContext,
    ) -> AccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(
                db,
                actor,
                ctx,
                "Only IT may approve or reject access requests.",
                metadata={"access_request_id": request_id},
            )
        request = project_repo.get_access_request(db, request_id)
        if request is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access request not found.")
        revoking = request.type == AccessRequestType.REVOKE.value
        # A revoke has no requester: the project manager is only stored on it because the column needs a person.
        if actor.id == request.target_user_id or (not revoking and actor.id == request.requested_by_user_id):
            self._deny(
                db,
                actor,
                ctx,
                "You cannot decide an access request that you made or that is about you. Another IT member must do it.",
                target_user_id=request.target_user_id,
                metadata={"access_request_id": request_id},
            )
        # Everything that changes access locks the project row first, then looks again.
        project = self._load_project(db, request.project_id, for_update=True)
        db.refresh(request)
        if request.status != AccessRequestStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Request is stale. {request.review_note}."
                if request.status == AccessRequestStatus.CANCELLED.value
                else f"This access request is already {request.status}.",
            )
        approve = payload.decision == "approve"
        if revoking and not approve:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A revoke cannot be rejected, because the person no longer needs this access. It is cancelled "
                "by itself when they need it again, for example when they are added back to the project.",
            )
        note = payload.review_note.strip()
        if not approve and not note:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A reason is required when rejecting an access request.",
            )

        resource = project_repo.get_resource(db, request.resource_id)
        if approve:
            # Things may have changed while it was pending, and opening the queue again has not cancelled it yet.
            ended = self._end_reason(db, project, request.target_user_id, request.expires_at)
            if revoking:
                stale = None if ended else _NEEDED_AGAIN
            elif resource.status != ResourceStatus.ACTIVE.value:
                stale = "The resource is retired"
            else:
                stale = _REVOKE_TEXT[ended] if ended else None
            if stale:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Request is stale. {stale}.")
        granting = approve and not revoking
        provider = _PROVIDER_FOR_KIND.get(resource.kind) if granting else None
        # No account yet and IT typed none: approve anyway; the person connects it themselves.
        connect_needed = bool(provider) and not self._link_identity(db, actor, request, provider, payload, ctx)

        request.status = (
            AccessRequestStatus.APPROVED.value if approve else AccessRequestStatus.REJECTED.value
        )
        request.reviewed_by_user_id = actor.id
        request.review_note = note
        request.reviewed_at = _utcnow()
        identity_contract.record_audit_log(
            db,
            event_type=f"access_request.{request.status}",
            status="success",
            detail=f"{request.status.capitalize()} {request.type} of {resource.kind} '{resource.ref}'",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=request.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "access_request_id": request.id,
                "project_id": request.project_id,
                "resource_id": request.resource_id,
                "type": request.type,
                "review_note": note,
            },
        )
        raised = []
        if granting:  # a revoke still pending for an older grant must not end this one
            raised, _ = self._sync_access(db, project, actor, ctx, user_id=request.target_user_id)
        db.commit()
        self._publish_revokes(db, raised)
        db.refresh(request)
        if revoking:
            return self._serialize_access_request(db, request)

        event_bus.publish(
            DomainEvent(
                name="projects.access_granted" if approve else "projects.access_rejected",
                payload={
                    "access_request_id": request.id,
                    "project_id": request.project_id,
                    "resource_kind": resource.kind,
                    "resource_ref": resource.ref,
                    "review_note": note,
                    "target_user_id": request.target_user_id,
                    "requested_by_user_id": request.requested_by_user_id,
                },
                db=db,
            )
        )
        if connect_needed:
            event_bus.publish(
                DomainEvent(
                    name="projects.account_connect_needed",
                    payload={
                        "access_request_id": request.id,
                        "project_id": request.project_id,
                        "provider": provider,
                        "resource_kind": resource.kind,
                        "resource_ref": resource.ref,
                        "target_user_id": request.target_user_id,
                    },
                    db=db,
                )
            )
        return self._serialize_access_request(db, request)

    # ---------- Tool accounts: IT views and corrects (US30) ----------

    def _serialize_identity(self, i: ExternalIdentity) -> ExternalIdentityOut:
        return ExternalIdentityOut(
            id=i.id,
            user_id=i.user_id,
            provider=ExternalProvider(i.provider),
            handle=i.handle,
            email=i.email,
            status=ExternalIdentityStatus(i.status),
            created_at=_as_utc(i.created_at) or _utcnow(),
        )

    def list_external_identities(
        self, db: Session, actor_user_id: str, user_id: str, ctx: RequestContext
    ) -> list[ExternalIdentityOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(db, actor, ctx, "Only IT may view recorded tool accounts.", target_user_id=user_id)
        return [self._serialize_identity(i) for i in project_repo.list_identities(db, user_id=user_id)]

    def update_external_identity(
        self,
        db: Session,
        actor_user_id: str,
        identity_id: str,
        payload: ExternalIdentityUpdateRequest,
        ctx: RequestContext,
    ) -> ExternalIdentityOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(
                db, actor, ctx, "Only IT may correct a recorded tool account.",
                metadata={"external_identity_id": identity_id},
            )
        identity = project_repo.get_identity(db, identity_id)
        if identity is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool account not found.")
        if identity.status != ExternalIdentityStatus.LINKED.value:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"This tool account is {identity.status}.")
        provider = identity.provider
        # Same normalisation and clash checks as _link_identity.
        handle = normalize_handle(provider, payload.handle) if payload.handle is not None else identity.handle
        if not handle:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Enter the person's {provider} account.")
        clash = project_repo.find_identity_by_handle(db, provider=provider, handle=handle)
        if clash is not None and clash.id != identity.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"The {provider} account '{handle}' is already linked to another person.",
            )
        email = payload.email.lower() if payload.email else identity.email
        if email:
            owner = project_repo.get_linked_identity_by_email(db, provider=provider, email=email)
            if owner is not None and owner.user_id != identity.user_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail="This email is already linked to another person."
                )
        before = {"handle": identity.handle, "email": identity.email}
        identity.handle, identity.email = handle, email
        identity_contract.record_audit_log(
            db,
            event_type="external_identity.corrected",
            status="success",
            detail=(
                f"Corrected {provider} account: handle '{before['handle']}' -> '{handle}', "
                f"email {before['email'] or 'none'} -> {email or 'none'}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=identity.user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"external_identity_id": identity.id, "provider": provider, "before": before,
                           "after": {"handle": handle, "email": email}},
        )
        db.commit()
        db.refresh(identity)
        return self._serialize_identity(identity)

    def _email_taken(self, db: Session, *, provider: str, email: str, user_id: str) -> bool:
        owner = project_repo.get_linked_identity_by_email(db, provider=provider, email=email)
        return owner is not None and owner.user_id != user_id

    def _identity_clash(
        self, db: Session, *, user_id: str, provider: str, handle: str
    ) -> tuple[ExternalIdentity | None, str | None]:
        """(the person's linked account, refusal): "mismatch" = they have a different one, "taken" = someone else's."""
        identity = project_repo.get_linked_identity(db, user_id=user_id, provider=provider)
        if identity is not None:
            return identity, ("mismatch" if handle and handle != identity.handle else None)
        # Any status: (provider, handle) is unique, so checked before insert to refuse rather than fail.
        if handle and project_repo.find_identity_by_handle(db, provider=provider, handle=handle) is not None:
            return None, "taken"
        return None, None

    def _link_identity(
        self,
        db: Session,
        actor: UserSummaryDTO,
        request: AccessRequest,
        provider: str,
        payload: AccessRequestReviewRequest,
        ctx: RequestContext,
    ) -> bool:
        """True when the person has (or now has) a linked account for provider."""
        handle = normalize_handle(provider, payload.handle or "")
        email = payload.email.lower() if payload.email else None
        if email and self._email_taken(db, provider=provider, email=email, user_id=request.target_user_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email is already linked to another person.",
            )
        identity, refusal = self._identity_clash(db, user_id=request.target_user_id, provider=provider, handle=handle)
        if refusal == "mismatch":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A different {provider} account ('{identity.handle}') is already linked to this person.",
            )
        if refusal == "taken":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"The {provider} account '{handle}' is already linked to another person.",
            )
        if identity is not None:
            # Already linked: no handle needed; an email fills a gap.
            if email and identity.email is None:
                identity.email = email
            return True
        if not handle:
            if email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Enter the person's {provider} account with the email, or leave both blank "
                    f"so they connect it themselves.",
                )
            return False
        identity = ExternalIdentity(
            user_id=request.target_user_id, provider=provider, handle=handle, email=email
        )
        db.add(identity)
        db.flush()
        identity_contract.record_audit_log(
            db,
            event_type="external_identity.linked",
            status="success",
            detail=f"Linked {provider} account '{handle}'",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=request.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "external_identity_id": identity.id,
                "access_request_id": request.id,
                "provider": provider,
                "handle": handle,
            },
        )
        return True

    def link_self_connected(
        self, db: Session, *, user_id: str, provider: str, handle: str, email: str | None, ctx: RequestContext
    ) -> str | None:
        """Link an account the person proved they own (OAuth). None when linked, else "taken" / "mismatch"."""
        handle = normalize_handle(provider, handle)
        email = email.strip().lower() if email else None
        if email and self._email_taken(db, provider=provider, email=email, user_id=user_id):
            email = None  # the proven account id wins; someone else's recorded email is left for IT to correct
        identity, refusal = self._identity_clash(db, user_id=user_id, provider=provider, handle=handle)
        if identity is not None and refusal is None:
            # The same account again: nothing to audit; only fill a missing email.
            if email and identity.email is None:
                identity.email = email
                db.commit()
            return None
        if refusal is None:
            identity = ExternalIdentity(user_id=user_id, provider=provider, handle=handle, email=email)
            db.add(identity)
            try:
                db.flush()
            except IntegrityError:  # a concurrent link of the same account won the race
                db.rollback()
                refusal = "taken"
        user = identity_contract.get_user_summary(db, user_id)
        identity_contract.record_audit_log(
            db,
            event_type="external_identity.self_connect_refused" if refusal else "external_identity.self_connected",
            status="denied" if refusal else "success",
            detail=f"Refused own {provider} account '{handle}': {refusal}"
            if refusal
            else f"Connected own {provider} account '{handle}'",
            actor_user_id=user_id,
            actor_email=user.email if user else None,
            target_user_id=user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"source": "self_connect", "provider": provider, "handle": handle, "reason": refusal}
            if refusal
            else {"external_identity_id": identity.id, "source": "self_connect", "provider": provider, "handle": handle},
        )
        db.commit()
        return refusal


project_service = ProjectService()


def _on_user_deactivated(e: DomainEvent) -> None:
    """identity.user_deactivated: memberships stay as they are, but every access needs a revoke (US31)."""
    project_service.do_due_access_work(e.db, user_id=e.payload["user_id"])


# Module import runs once per process, so this never doubles up (never subscribe in create_app()).
event_bus.subscribe("identity.user_deactivated", _on_user_deactivated)
