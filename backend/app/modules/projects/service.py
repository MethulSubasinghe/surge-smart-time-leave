from collections import Counter
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.contracts import JiraProjectDTO, integrations_contract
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
    JiraAutoSyncResultOut,
    JiraCatalogProjectOut,
    ProjectAssignPMRequest,
    ProjectImportJiraRequest,
    ProjectLinkRepoRequest,
    ProjectManagerOptionOut,
    ProjectMemberCreateRequest,
    ProjectMemberOut,
    ProjectOut,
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
    Business logic for Jira-Synced Projects, Sector PM & Employee Assignment,
    optional GitHub Repo mapping, and PM -> IT Project Resource Access.

    Projects are NEVER manually created in Surge — their canonical details
    (key, name, description, type, lead, URL) are drawn exclusively from
    IT's connected Jira Cloud site.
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
        importer = identity_contract.get_user_summary(db, project.created_by_user_id)
        pm = identity_contract.get_user_summary(db, project.project_manager_id)
        pm_is_valid = bool(pm and pm.is_project_manager)
        now = _utcnow()
        active_members = project_repo.list_members(db, project.id, active_only=True)
        pending_reqs = project_repo.list_resource_requests(
            db, project_id=project.id, status=ResourceAccessStatus.PENDING.value
        )
        return ProjectOut(
            id=project.id,
            code=project.code,
            jira_project_id=project.jira_project_id,
            name=project.name,
            description=project.description,
            jira_project_type=project.jira_project_type,
            jira_lead_name=project.jira_lead_name,
            jira_url=project.jira_url,
            atlassian_team_name=project.atlassian_team_name or "",
            github_repo=project.github_repo or "",
            department_code=project.department_code,
            department_name=project.department_name,
            status=ProjectStatus(project.status),
            imported_by_user_id=project.created_by_user_id,
            imported_by_name=importer.full_name if importer else "Jira Auto-Sync",
            imported_by_email=importer.email if importer else "",
            project_manager_id=project.project_manager_id,
            project_manager_name=pm.full_name if pm_is_valid and pm else "No PM in Jira team",
            project_manager_email=pm.email if pm_is_valid and pm else "",
            pm_detected=pm_is_valid,
            last_synced_at=_as_utc(project.last_synced_at) or now,
            created_at=_as_utc(project.created_at) or now,
            updated_at=_as_utc(project.updated_at) or now,
            member_count=len(active_members),
            pending_access_request_count=len(pending_reqs),
        )

    # ---------- Jira Team Member Matching & Automatic PM Detection ----------

    def _match_jira_members_to_surge(
        self,
        db: Session,
        jira_dto: JiraProjectDTO,
    ) -> tuple[list[tuple[UserSummaryDTO, str]], UserSummaryDTO | None]:
        """
        Matches Jira space members against active Surge accounts and automatically
        identifies the Project Manager from amongst those members.
        """
        active_users = identity_contract.list_all_active_users(db)
        by_jira_id = {
            u.jira_account_id.strip(): u for u in active_users if u.jira_account_id.strip()
        }
        by_email = {u.email.strip().lower(): u for u in active_users}
        by_name = {u.full_name.strip().lower(): u for u in active_users}

        matched_by_uid: dict[str, tuple[UserSummaryDTO, str]] = {}
        for jm in jira_dto.members:
            u = (
                by_jira_id.get(jm.account_id.strip())
                or by_email.get(jm.email.strip().lower())
                or by_name.get(jm.display_name.strip().lower())
            )
            if u is not None and u.id not in matched_by_uid:
                matched_by_uid[u.id] = (u, jm.jira_role or "Jira Team Member")

        # Also check Jira project lead directly even if members list was empty
        lead_user = (
            by_jira_id.get(jira_dto.lead_account_id.strip())
            or by_email.get(jira_dto.lead_email.strip().lower())
            or by_name.get(jira_dto.lead_name.strip().lower())
        )
        if lead_user is not None and lead_user.id not in matched_by_uid:
            matched_by_uid[lead_user.id] = (lead_user, "Project Lead")

        matched_list = list(matched_by_uid.values())

        # Detect the PM from amongst the matched Jira team members (preferring lead if they are a PM)
        pm_candidates = [u for u, _role in matched_list if u.is_project_manager]
        detected_pm: UserSummaryDTO | None = None
        if lead_user is not None and lead_user.is_project_manager:
            detected_pm = lead_user
        elif pm_candidates:
            detected_pm = pm_candidates[0]

        return matched_list, detected_pm

    def _infer_sector_from_jira_or_members(
        self,
        jira_dto: JiraProjectDTO,
        matched_members: list[tuple[UserSummaryDTO, str]],
        detected_pm: UserSummaryDTO | None,
    ) -> str:
        allowed_depts = {"design", "marketing", "technology", "robotics", "it", "hr"}
        if jira_dto.inferred_sector_code in allowed_depts:
            return jira_dto.inferred_sector_code
        if detected_pm is not None and detected_pm.department_code in allowed_depts:
            return detected_pm.department_code
        member_depts = [
            u.department_code for u, _ in matched_members if u.department_code in allowed_depts
        ]
        if member_depts:
            return Counter(member_depts).most_common(1)[0][0]
        return ""

    def _sync_project_members_from_jira(
        self,
        db: Session,
        project: Project,
        matched_members: list[tuple[UserSummaryDTO, str]],
        actor_id: str,
    ) -> None:
        """Replaces/updates ProjectMember rows to mirror the connected Jira space's members."""
        now = _utcnow()
        existing_rows = project_repo.list_members(db, project.id, active_only=False)
        existing_by_uid = {row.user_id: row for row in existing_rows}
        target_uids = {u.id for u, _ in matched_members}

        for u, jira_role in matched_members:
            row = existing_by_uid.get(u.id)
            role_label = "Project Manager" if u.is_project_manager else (jira_role or "Jira Team Member")
            if row is None:
                db.add(
                    ProjectMember(
                        project_id=project.id,
                        user_id=u.id,
                        role_on_project=role_label[:120],
                        assigned_by_user_id=actor_id,
                        is_active=True,
                        assigned_at=now,
                    )
                )
            else:
                row.is_active = True
                row.role_on_project = role_label[:120]
                row.removed_at = None
                row.removed_by_user_id = None

        for row in existing_rows:
            if row.is_active and row.user_id not in target_uids:
                row.is_active = False
                row.removed_at = now
                row.removed_by_user_id = actor_id
        db.flush()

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

    # ---------- Jira Live Catalog & GitHub Repo Options ----------

    def list_jira_catalog(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[JiraCatalogProjectOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not (actor.is_sector_manager or actor.is_leadership):
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers and Leadership may browse live Jira projects.",
            )
        jira_projects = integrations_contract.fetch_jira_projects(db)
        existing_active = {
            p.code.upper(): p
            for p in project_repo.list_projects(db, status=ProjectStatus.ACTIVE.value)
        }
        db.commit()
        return [
            JiraCatalogProjectOut(
                jira_project_id=jp.jira_project_id,
                key=jp.key,
                name=jp.name,
                description=jp.description,
                project_type=jp.project_type,
                lead_name=jp.lead_name,
                jira_url=jp.jira_url,
                atlassian_team_name=jp.atlassian_team_name,
                inferred_sector_code=jp.inferred_sector_code,
                matched_github_repo=jp.matched_github_repo,
                already_imported=jp.key.upper() in existing_active,
                imported_department_name=(
                    existing_active[jp.key.upper()].department_name
                    if jp.key.upper() in existing_active
                    else None
                ),
            )
            for jp in jira_projects
        ]

    def list_github_repos(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[str]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not (actor.is_sector_manager or actor.is_leadership or actor.is_project_manager):
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, Sector Managers, and Project Managers may list organization GitHub repositories.",
            )
        repos = integrations_contract.list_github_repos(db)
        db.commit()
        return repos

    # ---------- Import Project from Jira (Sector Manager Only) ----------

    def import_project_from_jira(
        self,
        db: Session,
        actor_user_id: str,
        payload: ProjectImportJiraRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_sector_manager:
            self._deny(
                db,
                actor,
                ctx,
                "Only client-sector Managers (Design, Marketing, Technology, Robotics) may import Jira projects.",
                metadata={"attempted_jira_key": payload.jira_project_key},
            )

        pm = self._validate_sector_pm(db, actor, payload.project_manager_id, ctx)

        target_key = payload.jira_project_key.strip().upper()
        jira_projects = integrations_contract.fetch_jira_projects(db)
        jira_match = next((jp for jp in jira_projects if jp.key.upper() == target_key), None)
        if jira_match is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"Project '{target_key}' was not found on Surge's connected Jira Cloud site. "
                    "Projects must be created in Jira first before importing."
                ),
            )

        now = _utcnow()
        existing = project_repo.get_by_code(db, jira_match.key)
        if existing is not None:
            if existing.status == ProjectStatus.ACTIVE.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Jira project '{jira_match.key}' is already active under {existing.department_name}.",
                )
            # Re-activate a previously archived Jira project with fresh Jira metadata
            existing.jira_project_id = jira_match.jira_project_id
            existing.name = jira_match.name
            existing.description = jira_match.description
            existing.jira_project_type = jira_match.project_type
            existing.jira_lead_name = jira_match.lead_name
            existing.jira_url = jira_match.jira_url
            existing.atlassian_team_name = jira_match.atlassian_team_name
            existing.github_repo = payload.github_repo.strip() or jira_match.matched_github_repo
            existing.department_code = actor.department_code
            existing.department_name = actor.department_name
            existing.status = ProjectStatus.ACTIVE.value
            existing.created_by_user_id = actor.id
            existing.project_manager_id = pm.id
            existing.last_synced_at = now
            project = existing
        else:
            project = Project(
                code=jira_match.key,
                jira_project_id=jira_match.jira_project_id,
                name=jira_match.name,
                description=jira_match.description,
                jira_project_type=jira_match.project_type,
                jira_lead_name=jira_match.lead_name,
                jira_url=jira_match.jira_url,
                atlassian_team_name=jira_match.atlassian_team_name,
                github_repo=payload.github_repo.strip() or jira_match.matched_github_repo,
                department_code=actor.department_code,
                department_name=actor.department_name,
                status=ProjectStatus.ACTIVE.value,
                created_by_user_id=actor.id,
                project_manager_id=pm.id,
                last_synced_at=now,
            )
            db.add(project)
        db.flush()

        matched_members, detected_pm = self._match_jira_members_to_surge(db, jira_match)
        if detected_pm is not None:
            project.project_manager_id = detected_pm.id
        self._sync_project_members_from_jira(db, project, matched_members, actor.id)

        identity_contract.record_audit_log(
            db,
            event_type="project.imported_from_jira",
            status="success",
            detail=(
                f"{actor.department_name} Manager imported Jira project "
                f"{project.code} ({project.name}) and assigned PM {pm.full_name}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=pm.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "jira_project_id": project.jira_project_id,
                "department_code": project.department_code,
                "project_manager_id": pm.id,
                "github_repo": project.github_repo,
            },
        )
        db.commit()
        db.refresh(project)

        event_bus.publish(
            DomainEvent(
                name="projects.imported_from_jira",
                payload={
                    "project_id": project.id,
                    "code": project.code,
                    "department_code": project.department_code,
                    "project_manager_id": pm.id,
                },
            )
        )
        return self._serialize(db, project)

    # ---------- Refresh Project Metadata from Jira ----------

    def sync_project_from_jira(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        can_sync = (
            actor.is_leadership
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or (actor.is_project_manager and project.project_manager_id == actor.id)
        )
        if not can_sync:
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, the owning Sector Manager, or the project's PM may sync project details from Jira.",
                metadata={"project_id": project_id},
            )

        jira_projects = integrations_contract.fetch_jira_projects(db)
        jira_match = next(
            (
                jp
                for jp in jira_projects
                if jp.jira_project_id == project.jira_project_id
                or jp.key.upper() == project.code.upper()
            ),
            None,
        )
        if jira_match is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Jira project '{project.code}' is no longer visible on the connected Jira Cloud site.",
            )

        matched_members, detected_pm = self._match_jira_members_to_surge(db, jira_match)

        project.code = jira_match.key
        project.jira_project_id = jira_match.jira_project_id
        project.name = jira_match.name
        project.description = jira_match.description
        project.jira_project_type = jira_match.project_type
        project.jira_lead_name = jira_match.lead_name
        project.jira_url = jira_match.jira_url
        if jira_match.atlassian_team_name:
            project.atlassian_team_name = jira_match.atlassian_team_name
        if not project.github_repo and jira_match.matched_github_repo:
            project.github_repo = jira_match.matched_github_repo
        if detected_pm is not None:
            project.project_manager_id = detected_pm.id
        else:
            dept_mgr = identity_contract.get_department_manager(db, project.department_code)
            project.project_manager_id = dept_mgr.id if dept_mgr else project.created_by_user_id
        project.last_synced_at = _utcnow()

        self._sync_project_members_from_jira(db, project, matched_members, actor.id)

        identity_contract.record_audit_log(
            db,
            event_type="project.synced_from_jira",
            status="success",
            detail=f"Synced {project.code} ({project.name}), team members, and PM from Jira Cloud",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "project_id": project.id,
                "project_code": project.code,
                "synced_members": len(matched_members),
                "detected_pm": detected_pm.email if detected_pm else "",
            },
        )
        db.commit()
        db.refresh(project)
        return self._serialize(db, project)

    def auto_sync_from_jira(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> JiraAutoSyncResultOut:
        """
        Syncs projects, Jira space team members, and auto-detected PMs (from amongst members)
        directly from Jira Cloud, plus auto-matches GitHub repositories.
        """
        actor = self._get_actor_summary(db, actor_user_id)
        if not (actor.is_sector_manager or actor.is_leadership or actor.is_project_manager):
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, Sector Managers, and Project Managers may sync projects from Jira.",
            )

        sector_names = {
            "design": "Design",
            "marketing": "Marketing",
            "technology": "Technology",
            "robotics": "Robotics",
            "it": "IT",
            "hr": "HR",
        }
        jira_projects = integrations_contract.fetch_jira_projects(db)
        now = _utcnow()
        imported_count = 0
        updated_count = 0
        unmatched_keys: list[str] = []
        touched: list[Project] = []

        for jp in jira_projects:
            matched_members, detected_pm = self._match_jira_members_to_surge(db, jp)
            existing = project_repo.get_by_code(db, jp.key)

            if existing is not None:
                if actor.is_sector_manager and existing.department_code != actor.department_code:
                    continue
                if actor.is_project_manager and (
                    existing.project_manager_id != actor.id
                    and (detected_pm is None or detected_pm.id != actor.id)
                ):
                    continue
                existing.jira_project_id = jp.jira_project_id
                existing.name = jp.name
                existing.description = jp.description
                existing.jira_project_type = jp.project_type
                existing.jira_lead_name = jp.lead_name
                existing.jira_url = jp.jira_url
                if jp.atlassian_team_name:
                    existing.atlassian_team_name = jp.atlassian_team_name
                if not existing.github_repo and jp.matched_github_repo:
                    existing.github_repo = jp.matched_github_repo
                if detected_pm is not None:
                    existing.project_manager_id = detected_pm.id
                else:
                    dept_mgr = identity_contract.get_department_manager(db, existing.department_code)
                    existing.project_manager_id = (
                        dept_mgr.id if dept_mgr else existing.created_by_user_id
                    )
                existing.last_synced_at = now
                self._sync_project_members_from_jira(db, existing, matched_members, actor.id)
                updated_count += 1
                touched.append(existing)
                continue

            sector_code = self._infer_sector_from_jira_or_members(
                jp, matched_members, detected_pm
            )
            if not sector_code:
                unmatched_keys.append(jp.key)
                continue
            if actor.is_sector_manager and sector_code != actor.department_code:
                continue
            if actor.is_project_manager and (detected_pm is None or detected_pm.id != actor.id):
                continue

            dept_mgr = identity_contract.get_department_manager(db, sector_code)
            owner_id = dept_mgr.id if dept_mgr else actor.id
            pm_id = detected_pm.id if detected_pm is not None else owner_id

            proj = Project(
                code=jp.key,
                jira_project_id=jp.jira_project_id,
                name=jp.name,
                description=jp.description,
                jira_project_type=jp.project_type,
                jira_lead_name=jp.lead_name,
                jira_url=jp.jira_url,
                atlassian_team_name=jp.atlassian_team_name,
                github_repo=jp.matched_github_repo,
                department_code=sector_code,
                department_name=sector_names.get(sector_code, sector_code.title()),
                status=ProjectStatus.ACTIVE.value,
                created_by_user_id=owner_id,
                project_manager_id=pm_id,
                last_synced_at=now,
            )
            db.add(proj)
            db.flush()
            self._sync_project_members_from_jira(db, proj, matched_members, actor.id)
            imported_count += 1
            touched.append(proj)

        identity_contract.record_audit_log(
            db,
            event_type="project.auto_synced_from_jira",
            status="success",
            detail=(
                f"Synced Jira projects & teams: {imported_count} imported, "
                f"{updated_count} updated, {len(unmatched_keys)} unmatched"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "imported_count": imported_count,
                "updated_count": updated_count,
                "unmatched_keys": unmatched_keys,
            },
        )
        db.commit()
        return JiraAutoSyncResultOut(
            imported_count=imported_count,
            updated_count=updated_count,
            unmatched_keys=unmatched_keys,
            projects=[self._serialize(db, p) for p in touched],
        )

    # ---------- Link Optional GitHub Repository (Sector Manager Only) ----------

    def link_github_repo(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectLinkRepoRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = project_repo.get_by_id(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

        can_link = (
            actor.is_leadership
            or (actor.is_sector_manager and project.department_code == actor.department_code)
            or (actor.is_project_manager and project.project_manager_id == actor.id)
        )
        if not can_link:
            self._deny(
                db,
                actor,
                ctx,
                "Only Leadership, the owning Sector Manager, or the project's PM may link a GitHub repository.",
                metadata={"project_id": project_id},
            )

        project.github_repo = payload.github_repo.strip()
        identity_contract.record_audit_log(
            db,
            event_type="project.github_repo_linked",
            status="success",
            detail=f"Updated GitHub repo for {project.code} to '{project.github_repo or 'unlinked'}'",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"project_id": project.id, "github_repo": project.github_repo},
        )
        db.commit()
        db.refresh(project)
        return self._serialize(db, project)

    # ---------- Reassign PM (Managed in Jira — Disabled in Surge) ----------

    def reassign_project_manager(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        payload: ProjectAssignPMRequest,
        ctx: RequestContext,
    ) -> ProjectOut:
        actor = self._get_actor_summary(db, actor_user_id)
        self._deny(
            db,
            actor,
            ctx,
            "Project Managers are detected automatically from the connected Jira space's team members.",
            metadata={"project_id": project_id},
        )
        raise AssertionError("Unreachable")

    # ---------- Archive / Untrack Jira Project (Sector Manager Only) ----------

    def archive_project(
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
                "Only client-sector Managers may archive tracked Jira projects.",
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
                "Sector Managers can only archive projects in their own sector.",
                metadata={"project_id": project_id, "project_sector": project.department_code},
            )

        if project.status != ProjectStatus.ACTIVE.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only active projects can be archived.",
            )

        project.status = ProjectStatus.ARCHIVED.value
        identity_contract.record_audit_log(
            db,
            event_type="project.archived",
            status="success",
            detail=f"{actor.department_name} Manager archived tracked Jira project {project.code}",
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
        self._deny(
            db,
            actor,
            ctx,
            "Team assignment is managed in Jira and synced automatically.",
            metadata={"project_id": project_id, "target_user_id": payload.user_id},
        )
        raise AssertionError("Unreachable")

    def remove_employee_from_project(
        self,
        db: Session,
        actor_user_id: str,
        project_id: str,
        member_id: str,
        ctx: RequestContext,
    ) -> dict:
        actor = self._get_actor_summary(db, actor_user_id)
        self._deny(
            db,
            actor,
            ctx,
            "Team assignment is managed in Jira and synced automatically.",
            metadata={"project_id": project_id, "member_id": member_id},
        )
        raise AssertionError("Unreachable")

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

    def revoke_all_for_terminated_user(
        self, db: Session, user_id: str, actor_user_id: str
    ) -> int:
        """
        Called by identity_service before deleting a terminated user row.
        Removes project memberships & resource access records referencing the user,
        and reassigns project ownership/PM FKs to the owning Sector Manager or IT reviewer.
        """
        from sqlalchemy import select

        # Reassign any projects owned or managed by this user
        for project in project_repo.list_projects(db):
            if project.project_manager_id == user_id or project.created_by_user_id == user_id:
                sector_mgr = identity_contract.get_department_manager(db, project.department_code)
                fallback_id = (
                    sector_mgr.id
                    if (sector_mgr and sector_mgr.id != user_id)
                    else actor_user_id
                )
                if project.project_manager_id == user_id:
                    project.project_manager_id = fallback_id
                if project.created_by_user_id == user_id:
                    project.created_by_user_id = fallback_id

        # Remove project memberships for this user & update assigned_by/removed_by FKs
        all_members = list(db.scalars(select(ProjectMember)).all())
        for m in all_members:
            if m.user_id == user_id:
                db.delete(m)
            else:
                if m.assigned_by_user_id == user_id:
                    m.assigned_by_user_id = actor_user_id
                if m.removed_by_user_id == user_id:
                    m.removed_by_user_id = None

        # Remove resource access requests targeting or requested by this user
        revoked_count = 0
        all_reqs = list(db.scalars(select(ProjectResourceAccessRequest)).all())
        for req in all_reqs:
            if req.target_user_id == user_id or req.requested_by_pm_id == user_id:
                if req.status in (
                    ResourceAccessStatus.GRANTED.value,
                    ResourceAccessStatus.PENDING.value,
                ):
                    revoked_count += 1
                db.delete(req)
            elif req.reviewed_by_it_id == user_id:
                req.reviewed_by_it_id = None

        db.flush()
        return revoked_count


project_service = ProjectService()
