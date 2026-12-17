from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.contracts import integrations_contract
from app.modules.integrations.models import WorktoolProvider
from app.modules.projects.models import (
    Project,
    ProjectMember,
    ProjectResourceAccessRequest,
    ProjectStatus,
    ResourceAccessLevel,
    ResourceAccessStatus,
)
from app.modules.projects.repository import project_repo
from app.modules.projects.schemas import (
    ProjectAssignPMRequest,
    ProjectCreateRequest,
    ProjectManagerOptionOut,
    ProjectMemberCreateRequest,
    ProjectMemberOut,
    ProjectOut,
    ProjectReviewRequest,
    ResourceAccessRequestCreate,
    ResourceAccessRequestOut,
    ResourceAccessReviewRequest,
    ResourceAccessRevokeRequest,
    SectorEmployeeOptionOut,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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
        active_members = project_repo.list_members(db, project.id, active_only=True)
        pending_reqs = project_repo.list_resource_requests(
            db, project_id=project.id, status=ResourceAccessStatus.PENDING.value
        )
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
            member_count=len(active_members),
            pending_access_request_count=len(pending_reqs),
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
                },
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

    # ---------- Manager: Assign Employees to a Project ----------

    def _serialize_member(self, db: Session, member: ProjectMember) -> ProjectMemberOut:
        u = identity_contract.get_user_summary(db, member.user_id)
        assigner = identity_contract.get_user_summary(db, member.assigned_by_user_id)
        return ProjectMemberOut(
            id=member.id,
            project_id=member.project_id,
            user_id=member.user_id,
            user_name=u.full_name if u else "Unknown User",
            user_email=u.email if u else "",
            user_role=u.role if u else "employee",
            employment_type=u.employment_type if u else "full_time",
            weekly_capacity_hours=u.weekly_capacity_hours if u else 40.0,
            role_on_project=member.role_on_project,
            assigned_by_user_id=member.assigned_by_user_id,
            assigned_by_name=assigner.full_name if assigner else "Sector Manager",
            is_active=member.is_active,
            assigned_at=_as_utc(member.assigned_at) or _utcnow(),
        )

    def list_sector_employees(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[SectorEmployeeOptionOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may retrieve assignable employees in their sector.",
            )
        staff = identity_contract.list_department_employees(db, actor.department_code)
        # Exclude the Sector Manager themselves from assignable project staff
        return [
            SectorEmployeeOptionOut(
                id=s.id,
                email=s.email,
                full_name=s.full_name,
                role=s.role,
                department_code=s.department_code,
                department_name=s.department_name,
                employment_type=s.employment_type,
                weekly_capacity_hours=s.weekly_capacity_hours,
            )
            for s in staff
            if s.role in ("employee", "project_manager")
        ]

    def list_my_assigned_projects(self, db: Session, actor_user_id: str) -> list[ProjectOut]:
        """Returns active projects where the current user is an assigned member or assigned PM."""
        actor = self._get_actor_summary(db, actor_user_id)
        member_proj_ids = set(project_repo.list_user_active_project_ids(db, actor.id))
        active_projects = project_repo.list_projects(db, status=ProjectStatus.ACTIVE.value)
        visible = [
            p for p in active_projects if p.id in member_proj_ids or p.project_manager_id == actor.id
        ]
        return [self._serialize(db, p) for p in visible]

    def list_project_members(
        self, db: Session, actor_user_id: str, project_id: str, ctx: RequestContext
    ) -> list[ProjectMemberOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        can_view = (
            actor.is_leadership
            or actor.is_it
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or (actor.is_project_manager and project.project_manager_id == actor.id)
            or (project_repo.get_active_member(db, project.id, actor.id) is not None)
        )
        if not can_view:
            self._deny(
                db,
                actor,
                ctx,
                "You do not have permission to view assigned members of this project.",
                metadata={"project_id": project_id},
            )
        members = project_repo.list_members(db, project.id, active_only=True)
        return [self._serialize_member(db, m) for m in members]

    def assign_employee_to_project(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectMemberCreateRequest,
        ctx: RequestContext,
    ) -> ProjectMemberOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may assign employees to a project.",
                metadata={"project_id": project_id, "target_user_id": payload.user_id},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        if project.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                f"Managers can only assign employees to projects in their own sector ({actor.department_name}).",
                metadata={"project_id": project_id, "project_sector": project.department_code},
            )
        if project.status != ProjectStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Employees can only be assigned to active (Leadership-confirmed) projects.",
            )

        target = identity_contract.get_user_summary(db, payload.user_id)
        if target is None or not target.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active employee not found."
            )
        if target.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                f"Managers can only assign employees from their own sector ({actor.department_name}).",
                target_user_id=target.id,
                metadata={"target_sector": target.department_code},
            )
        if target.role not in ("employee", "project_manager"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only sector employees or project managers can be assigned to a project team.",
            )

        if project_repo.get_active_member(db, project.id, target.id) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{target.full_name} is already assigned to project {project.code}.",
            )

        member = ProjectMember(
            project_id=project.id,
            user_id=target.id,
            role_on_project=payload.role_on_project.strip(),
            assigned_by_user_id=actor.id,
            is_active=True,
        )
        db.add(member)
        db.flush()

        identity_contract.record_audit_log(
            db,
            event_type="project.member_assigned",
            status="success",
            detail=f"{actor.department_name} Manager assigned {target.full_name} to {project.code} ({member.role_on_project})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "role_on_project": member.role_on_project,
            },
        )
        db.commit()
        db.refresh(member)
        return self._serialize_member(db, member)

    def remove_employee_from_project(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        member_id: str,
        ctx: RequestContext,
    ) -> dict:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers may remove employees from a project.",
                metadata={"project_id": project_id, "member_id": member_id},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        if project.department_code != actor.department_code:
            self._deny(
                db,
                actor,
                ctx,
                "Managers can only remove members from projects in their own sector.",
                metadata={"project_id": project_id},
            )

        member = project_repo.get_member_by_id(db, member_id)
        if member is None or member.project_id != project.id or not member.is_active:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active project member not found.")

        now = _utcnow()
        member.is_active = False
        member.removed_at = now
        member.removed_by_user_id = actor.id

        # Cancel any still-pending resource access requests for this user on this project
        pending_reqs = project_repo.list_resource_requests(
            db,
            project_id=project.id,
            target_user_id=member.user_id,
            status=ResourceAccessStatus.PENDING.value,
        )
        for req in pending_reqs:
            req.status = ResourceAccessStatus.CANCELLED.value
            req.review_note = "Cancelled automatically when employee was removed from project"
            req.reviewed_at = now

        identity_contract.record_audit_log(
            db,
            event_type="project.member_removed",
            status="success",
            detail=f"{actor.department_name} Manager removed member from project {project.code}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=member.user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"project_id": project.id, "project_code": project.code},
        )
        db.commit()
        return {"message": "Member removed from project."}

    # ---------- PM -> IT: Project Resource Access Requests ----------

    def _serialize_resource_request(
        self, db: Session, req: ProjectResourceAccessRequest
    ) -> ResourceAccessRequestOut:
        project = project_repo.get_by_id(db, req.project_id)
        target = identity_contract.get_user_summary(db, req.target_user_id)
        pm = identity_contract.get_user_summary(db, req.requested_by_pm_id)
        reviewer = (
            identity_contract.get_user_summary(db, req.reviewed_by_it_id)
            if req.reviewed_by_it_id
            else None
        )
        return ResourceAccessRequestOut(
            id=req.id,
            project_id=req.project_id,
            project_code=project.code if project else "",
            project_name=project.name if project else "",
            department_code=project.department_code if project else "",
            department_name=project.department_name if project else "",
            target_user_id=req.target_user_id,
            target_user_name=target.full_name if target else "Unknown Employee",
            target_user_email=target.email if target else "",
            requested_by_pm_id=req.requested_by_pm_id,
            requested_by_pm_name=pm.full_name if pm else "Project Manager",
            reviewed_by_it_id=req.reviewed_by_it_id,
            reviewed_by_it_name=reviewer.full_name if reviewer else None,
            provider=WorktoolProvider(req.provider),
            resource_identifier=req.resource_identifier,
            access_level=ResourceAccessLevel(req.access_level),
            external_username=req.external_username,
            justification=req.justification,
            status=ResourceAccessStatus(req.status),
            worktool_sync_status=req.worktool_sync_status,
            worktool_sync_detail=req.worktool_sync_detail,
            review_note=req.review_note or "",
            created_at=_as_utc(req.created_at) or _utcnow(),
            reviewed_at=_as_utc(req.reviewed_at),
        )

    def list_resource_access_requests(
        self,
        db: Session,
        actor_user_id: str,
        ctx: RequestContext,
        *,
        project_id: str | None = None,
        status_filter: str | None = None,
        provider: str | None = None,
    ) -> list[ResourceAccessRequestOut]:
        actor = self._get_actor_summary(db, actor_user_id)

        if actor.is_hr:
            self._deny(
                db,
                actor,
                ctx,
                "Project worktool resource access requests are managed by Project Managers and IT.",
            )

        if actor.is_it or actor.is_leadership:
            rows = project_repo.list_resource_requests(
                db, project_id=project_id, status=status_filter, provider=provider
            )
        elif actor.is_sector_manager:
            sector_projects = project_repo.list_projects(db, department_code=actor.department_code)
            allowed_ids = [p.id for p in sector_projects]
            if project_id and project_id not in allowed_ids:
                self._deny(
                    db,
                    actor,
                    ctx,
                    "Sector Managers can only view resource access requests for projects in their sector.",
                    metadata={"project_id": project_id},
                )
            rows = project_repo.list_resource_requests(
                db,
                project_id=project_id,
                project_ids=None if project_id else allowed_ids,
                status=status_filter,
                provider=provider,
            )
        elif actor.is_project_manager:
            pm_projects = project_repo.list_projects(db, project_manager_id=actor.id)
            allowed_ids = [p.id for p in pm_projects]
            if project_id and project_id not in allowed_ids:
                self._deny(
                    db,
                    actor,
                    ctx,
                    "Project Managers can only view resource access requests for projects they manage.",
                    metadata={"project_id": project_id},
                )
            rows = project_repo.list_resource_requests(
                db,
                project_id=project_id,
                project_ids=None if project_id else allowed_ids,
                status=status_filter,
                provider=provider,
            )
        else:
            # Base employees see only their own resource access records
            rows = project_repo.list_resource_requests(
                db,
                project_id=project_id,
                target_user_id=actor.id,
                status=status_filter,
                provider=provider,
            )

        return [self._serialize_resource_request(db, r) for r in rows]

    def request_resource_access(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ResourceAccessRequestCreate,
        ctx: RequestContext,
    ) -> ResourceAccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_project_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only the assigned Project Manager may request project resource access for employees.",
                metadata={"project_id": project_id},
            )

        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        if project.project_manager_id != actor.id:
            self._deny(
                db,
                actor,
                ctx,
                "You can only request resource access for projects where you are the assigned Project Manager.",
                metadata={"project_id": project_id},
            )
        if project.status != ProjectStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Resource access can only be requested for active projects.",
            )

        # Ensure target employee is actively assigned to this project (or is the PM themselves)
        is_member = (
            payload.target_user_id == project.project_manager_id
            or project_repo.get_active_member(db, project.id, payload.target_user_id) is not None
        )
        if not is_member:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The Sector Manager must assign this employee to the project before requesting resource access.",
            )

        # Ensure IT has connected the company worktool first
        prov_status = integrations_contract.get_provider_status(db, payload.provider.value)
        if not prov_status.is_connected:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"IT has not connected the company {payload.provider.value} integration yet. Ask IT to connect it first.",
            )

        dup = project_repo.find_duplicate_resource_request(
            db,
            project_id=project.id,
            target_user_id=payload.target_user_id,
            provider=payload.provider.value,
            resource_identifier=payload.resource_identifier,
        )
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A {dup.status} access request already exists for this employee on '{payload.resource_identifier}'.",
            )

        req = ProjectResourceAccessRequest(
            project_id=project.id,
            target_user_id=payload.target_user_id,
            requested_by_pm_id=actor.id,
            provider=payload.provider.value,
            resource_identifier=payload.resource_identifier.strip(),
            access_level=payload.access_level.value,
            external_username=payload.external_username.strip(),
            justification=payload.justification.strip(),
            status=ResourceAccessStatus.PENDING.value,
        )
        db.add(req)
        db.flush()

        target = identity_contract.get_user_summary(db, payload.target_user_id)
        identity_contract.record_audit_log(
            db,
            event_type="project.resource_access_requested",
            status="success",
            detail=(
                f"PM {actor.full_name} requested {req.provider} ({req.resource_identifier}, {req.access_level}) "
                f"access for {target.full_name if target else payload.target_user_id} on {project.code}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=payload.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "request_id": req.id,
                "project_id": project.id,
                "project_code": project.code,
                "provider": req.provider,
                "resource_identifier": req.resource_identifier,
                "access_level": req.access_level,
            },
        )
        db.commit()
        db.refresh(req)
        return self._serialize_resource_request(db, req)

    def cancel_resource_access_request(
        self, db: Session, actor_user_id: str, request_id: str, ctx: RequestContext
    ) -> ResourceAccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        req = project_repo.get_resource_request(db, request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource access request not found.")
        if req.requested_by_pm_id != actor.id:
            self._deny(
                db,
                actor,
                ctx,
                "Only the requesting Project Manager may cancel a pending resource access request.",
                metadata={"request_id": request_id},
            )
        if req.status != ResourceAccessStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only pending resource access requests can be cancelled.",
            )
        req.status = ResourceAccessStatus.CANCELLED.value
        req.reviewed_at = _utcnow()
        identity_contract.record_audit_log(
            db,
            event_type="project.resource_access_cancelled",
            status="success",
            detail=f"PM cancelled pending {req.provider} resource access request ({req.resource_identifier})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=req.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"request_id": req.id},
        )
        db.commit()
        db.refresh(req)
        return self._serialize_resource_request(db, req)

    def review_resource_access_request(
        self,
        db: Session,
        actor_user_id: str,
        request_id: str,
        payload: ResourceAccessReviewRequest,
        ctx: RequestContext,
    ) -> ResourceAccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(
                db,
                actor,
                ctx,
                "Only IT staff may grant or reject project resource access requests.",
                metadata={"request_id": request_id},
            )

        req = project_repo.get_resource_request(db, request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource access request not found.")
        if req.status != ResourceAccessStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This resource access request is already {req.status}.",
            )

        now = _utcnow()
        note = payload.review_note.strip()
        target = identity_contract.get_user_summary(db, req.target_user_id)

        if payload.decision == "reject":
            if len(note) < 3:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A review note (min 3 characters) is required when rejecting a resource access request.",
                )
            req.status = ResourceAccessStatus.REJECTED.value
            req.reviewed_by_it_id = actor.id
            req.review_note = note
            req.reviewed_at = now

            identity_contract.record_audit_log(
                db,
                event_type="project.resource_access_rejected",
                status="success",
                detail=f"IT rejected {req.provider} access ({req.resource_identifier}) for {target.email if target else req.target_user_id}: {note}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=req.target_user_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"request_id": req.id, "provider": req.provider, "review_note": note},
            )
            db.commit()
            db.refresh(req)
            return self._serialize_resource_request(db, req)

        # Decision == "grant" -> invoke integrations_contract to sync with company Jira/GitHub/Calendar
        outcome = integrations_contract.provision_project_resource_access(
            db,
            provider=req.provider,
            target_email=target.email if target else "",
            resource_identifier=req.resource_identifier,
            access_level=req.access_level,
            external_username=req.external_username,
        )
        req.status = ResourceAccessStatus.GRANTED.value
        req.reviewed_by_it_id = actor.id
        req.worktool_sync_status = outcome.sync_status
        req.worktool_sync_detail = outcome.detail[:500]
        req.review_note = note or "Access granted by IT"
        req.reviewed_at = now

        identity_contract.record_audit_log(
            db,
            event_type="project.resource_access_granted",
            status="success",
            detail=f"IT granted {req.provider} ({req.resource_identifier}, {req.access_level}) to {target.email if target else req.target_user_id}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=req.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "request_id": req.id,
                "provider": req.provider,
                "resource_identifier": req.resource_identifier,
                "access_level": req.access_level,
                "worktool_sync_status": req.worktool_sync_status,
            },
        )
        db.commit()
        db.refresh(req)
        return self._serialize_resource_request(db, req)

    def revoke_resource_access(
        self,
        db: Session,
        actor_user_id: str,
        request_id: str,
        payload: ResourceAccessRevokeRequest,
        ctx: RequestContext,
    ) -> ResourceAccessRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(
                db,
                actor,
                ctx,
                "Only IT staff may revoke granted project resource access.",
                metadata={"request_id": request_id},
            )
        req = project_repo.get_resource_request(db, request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource access request not found.")
        if req.status != ResourceAccessStatus.GRANTED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only currently granted resource access can be revoked.",
            )
        req.status = ResourceAccessStatus.REVOKED.value
        req.reviewed_by_it_id = actor.id
        req.review_note = payload.reason.strip()
        req.reviewed_at = _utcnow()
        identity_contract.record_audit_log(
            db,
            event_type="project.resource_access_revoked",
            status="success",
            detail=f"IT revoked {req.provider} access ({req.resource_identifier}): {req.review_note}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=req.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"request_id": req.id, "reason": req.review_note},
        )
        db.commit()
        db.refresh(req)
        return self._serialize_resource_request(db, req)


project_service = ProjectService()
