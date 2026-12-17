from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.projects.models import Project, ProjectStatus
from app.modules.projects.repository import project_repo
from app.modules.projects.schemas import (
    ProjectAssignPMRequest,
    ProjectCreateRequest,
    ProjectManagerOptionOut,
    ProjectOut,
    ProjectReviewRequest,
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


project_service = ProjectService()
