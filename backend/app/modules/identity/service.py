import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.events import DomainEvent, event_bus
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    validate_password_strength,
    verify_password,
)
from app.modules.identity.models import (
    AccountRequest,
    AccountRequestStatus,
    AccountRequestType,
    Department,
    DepartmentCode,
    DepartmentKind,
    EMPLOYMENT_CONTRACT_DEFAULTS,
    EmploymentType,
    PmElevation,
    RefreshToken,
    SecurityAuditLog,
    User,
    UserPrivacySetting,
    UserRole,
)
from app.modules.identity.repository import identity_repo
from app.modules.identity.schemas import (
    AccountRequestOut,
    AccountRequestReview,
    AuditLogOut,
    DemoAccountOut,
    DepartmentHierarchyOut,
    DepartmentSummaryOut,
    LifecycleRequestCreate,
    OnboardingRequestCreate,
    PmElevationCreate,
    PmElevationOut,
    PrivacySettingsOut,
    PrivacySettingsUpdate,
    SessionOut,
    TokenResponse,
    UserCapabilities,
    UserCreateRequest,
    UserOut,
    UserStatusRequest,
    UserUpdateRequest,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class RequestContext:
    ip_address: str = ""
    user_agent: str = ""


class IdentityService:
    """
    Core business logic for Surge's Identity, Hierarchy, Security, RBAC, and PM Elevation module.
    """

    # ---------- Role & Department Capability Helpers ----------

    def is_it(self, user: User) -> bool:
        return user.department.code == DepartmentCode.IT.value

    def is_hr(self, user: User) -> bool:
        return user.department.code == DepartmentCode.HR.value

    def is_leadership(self, user: User) -> bool:
        return (
            user.role == UserRole.LEADERSHIP.value
            and user.department.code == DepartmentCode.LEADERSHIP.value
        )

    def is_department_manager(self, user: User) -> bool:
        return user.role == UserRole.MANAGER.value

    def is_sector_manager(self, user: User) -> bool:
        return (
            user.role == UserRole.MANAGER.value
            and user.department.kind == DepartmentKind.SECTOR.value
        )

    def has_active_pm_elevation(self, user: User) -> bool:
        return any(e.is_active for e in user.pm_elevations)

    def compute_capabilities(self, user: User) -> UserCapabilities:
        it = self.is_it(user)
        hr = self.is_hr(user)
        leadership = self.is_leadership(user)
        mgr = self.is_department_manager(user)
        sector_mgr = self.is_sector_manager(user)
        is_pm = self.has_active_pm_elevation(user)
        return UserCapabilities(
            can_manage_users=it or hr,
            can_edit_users=hr,
            can_submit_account_requests=hr,
            can_review_account_requests=it,
            can_run_security_ops=it,
            can_view_audit_logs=it or hr or leadership,
            can_view_full_directory=it or hr or leadership,
            can_grant_pm_elevation=sector_mgr,
            can_export_payroll=hr,
            # Strictly scoped capacity visibility: ONLY Department Managers (non-HR) and active PMs
            can_view_team_capacity=(mgr and not hr) or is_pm,
            is_project_manager=is_pm,
        )

    def serialize_pm_elevation(self, elevation: PmElevation) -> PmElevationOut:
        return PmElevationOut(
            id=elevation.id,
            user_id=elevation.user_id,
            user_name=elevation.user.full_name,
            user_email=elevation.user.email,
            department_code=elevation.department.code,
            department_name=elevation.department.name,
            granted_by_manager_id=elevation.granted_by_manager_id,
            granted_by_manager_name=elevation.granted_by.full_name,
            project_scope_code=elevation.project_scope_code,
            project_scope_name=elevation.project_scope_name,
            project_id=elevation.project_id,
            is_active=elevation.is_active,
            granted_at=_as_utc(elevation.granted_at) or _utcnow(),
            revoked_at=_as_utc(elevation.revoked_at),
        )

    def serialize_user(self, user: User, *, include_privacy: bool = False) -> UserOut:
        now = _utcnow()
        locked_until = _as_utc(user.locked_until)
        is_locked = bool(locked_until and locked_until > now)
        active_pms = [
            self.serialize_pm_elevation(e) for e in user.pm_elevations if e.is_active
        ]
        privacy_out = None
        if include_privacy and user.privacy_setting is not None:
            privacy_out = PrivacySettingsOut.model_validate(user.privacy_setting)

        return UserOut(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=UserRole(user.role),
            department_code=DepartmentCode(user.department.code),
            department_name=user.department.name,
            department_kind=DepartmentKind(user.department.kind),
            job_title=user.job_title,
            employment_type=EmploymentType(user.employment_type),
            weekly_capacity_hours=user.weekly_capacity_hours,
            paid_leave_eligible=user.paid_leave_eligible,
            contract_start_date=user.contract_start_date,
            contract_end_date=user.contract_end_date,
            manager_id=user.manager_id,
            manager_name=user.manager.full_name if user.manager else None,
            is_active=user.is_active,
            is_locked=is_locked,
            locked_until=locked_until if is_locked else None,
            failed_login_attempts=user.failed_login_attempts,
            last_login_at=_as_utc(user.last_login_at),
            created_at=_as_utc(user.created_at) or now,
            active_pm_elevations=active_pms,
            privacy=privacy_out,
            capabilities=self.compute_capabilities(user),
        )

    def _deny(
        self,
        db: Session,
        actor: User,
        ctx: RequestContext,
        detail: str,
        *,
        target_user_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        identity_repo.add_audit_log(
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

    # ---------- Authentication, Refresh Rotation & Sessions ----------

    def _issue_session_tokens(
        self,
        db: Session,
        user: User,
        ctx: RequestContext,
        *,
        token_family_id: str | None = None,
    ) -> TokenResponse:
        settings = get_settings()
        family_id = token_family_id or str(uuid.uuid4())
        raw_refresh = generate_refresh_token()
        expires_at = _utcnow() + timedelta(days=settings.refresh_token_expire_days)

        refresh_row = RefreshToken(
            user_id=user.id,
            token_family_id=family_id,
            token_hash=hash_token(raw_refresh),
            user_agent=ctx.user_agent[:255],
            ip_address=ctx.ip_address[:64],
            expires_at=expires_at,
        )
        db.add(refresh_row)
        db.flush()

        access_token, expires_in = create_access_token(
            subject=user.id,
            claims={
                "email": user.email,
                "role": user.role,
                "dept": user.department.code,
            },
        )
        identity_repo.get_or_create_privacy(db, user.id)
        db.commit()

        refreshed_user = identity_repo.get_user_by_id(db, user.id)
        assert refreshed_user is not None
        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=expires_in,
            user=self.serialize_user(refreshed_user, include_privacy=True),
        )

    def login(self, db: Session, email: str, password: str, ctx: RequestContext) -> TokenResponse:
        settings = get_settings()
        user = identity_repo.get_user_by_email(db, email)
        now = _utcnow()

        if user is None:
            identity_repo.add_audit_log(
                db,
                event_type="auth.login_failed",
                status="failure",
                detail="Unknown email address",
                actor_email=email.strip().lower(),
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        if not user.is_active:
            identity_repo.add_audit_log(
                db,
                event_type="auth.login_failed",
                status="denied",
                detail="Account is deactivated",
                actor_user_id=user.id,
                actor_email=user.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account has been deactivated. Contact IT or HR.",
            )

        locked_until = _as_utc(user.locked_until)
        if locked_until and locked_until > now:
            remaining_mins = max(1, int((locked_until - now).total_seconds() // 60) + 1)
            identity_repo.add_audit_log(
                db,
                event_type="auth.login_blocked_locked",
                status="denied",
                detail="Login attempted while account is locked",
                actor_user_id=user.id,
                actor_email=user.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"Account temporarily locked after failed logins. Try again in ~{remaining_mins} minute(s) or contact IT.",
            )

        if not verify_password(password, user.password_hash):
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= settings.max_failed_login_attempts:
                user.locked_until = now + timedelta(minutes=settings.account_lockout_minutes)
                identity_repo.add_audit_log(
                    db,
                    event_type="auth.account_locked",
                    status="failure",
                    detail=f"Account locked after {user.failed_login_attempts} failed attempts",
                    actor_user_id=user.id,
                    actor_email=user.email,
                    ip_address=ctx.ip_address,
                    user_agent=ctx.user_agent,
                    metadata_json={"lockout_minutes": settings.account_lockout_minutes},
                )
            else:
                identity_repo.add_audit_log(
                    db,
                    event_type="auth.login_failed",
                    status="failure",
                    detail="Invalid password",
                    actor_user_id=user.id,
                    actor_email=user.email,
                    ip_address=ctx.ip_address,
                    user_agent=ctx.user_agent,
                    metadata_json={"failed_attempts": user.failed_login_attempts},
                )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        identity_repo.add_audit_log(
            db,
            event_type="auth.login_success",
            status="success",
            detail="User authenticated via password",
            actor_user_id=user.id,
            actor_email=user.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        return self._issue_session_tokens(db, user, ctx)

    def demo_login(self, db: Session, email: str, ctx: RequestContext) -> TokenResponse:
        settings = get_settings()
        if not settings.enable_demo_login:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Demo login is disabled in this environment.",
            )
        user = identity_repo.get_user_by_email(db, email)
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Demo account not found or inactive.",
            )
        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = _utcnow()
        identity_repo.add_audit_log(
            db,
            event_type="auth.demo_login",
            status="success",
            detail="Authenticated via one-click demo login",
            actor_user_id=user.id,
            actor_email=user.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        return self._issue_session_tokens(db, user, ctx)

    def list_demo_accounts(self, db: Session) -> list[DemoAccountOut]:
        settings = get_settings()
        if not settings.enable_demo_login:
            return []
        featured_emails = [
            ("it.manager@surge.global", "IT Security & Access", "Approve HR account requests, unlocks, password resets, sessions & Audit Logs"),
            ("hr.manager@surge.global", "HR Source of Truth", "Submit onboarding/deactivation requests to IT, edit profiles/contracts & Audit Logs"),
            ("tech.manager@surge.global", "Sector Manager (Tech)", "Technology roster, grant/revoke PM elevations & team capacity"),
            ("design.manager@surge.global", "Sector Manager (Design)", "Design roster & Design-scoped PM elevation isolation"),
            ("alex.rivera@surge.global", "Employee + Elevated PM", "Technology engineer with Manager-granted PM project scope"),
            ("maya.fernando@surge.global", "Intern (30h/wk)", "Technology intern with fixed-term contract & 30h capacity"),
            ("liam.perera@surge.global", "Part-Time (20h/wk)", "Design employee with 20h/wk contracted baseline"),
            ("devon.silva@surge.global", "Consultant (40h/wk)", "Robotics fixed-term consultant (no paid leave)"),
            ("elena.vance@surge.global", "Leadership", "Executive read-only org directory & security audit overview"),
        ]
        result: list[DemoAccountOut] = []
        for email, badge, summary in featured_emails:
            user = identity_repo.get_user_by_email(db, email)
            if user and user.is_active:
                result.append(
                    DemoAccountOut(
                        email=user.email,
                        full_name=user.full_name,
                        role=UserRole(user.role),
                        department_code=DepartmentCode(user.department.code),
                        department_name=user.department.name,
                        job_title=user.job_title,
                        employment_type=EmploymentType(user.employment_type),
                        weekly_capacity_hours=user.weekly_capacity_hours,
                        badge=badge,
                        summary=summary,
                    )
                )
        return result

    def refresh_session(self, db: Session, raw_refresh_token: str, ctx: RequestContext) -> TokenResponse:
        token_hash = hash_token(raw_refresh_token)
        token_row = identity_repo.get_refresh_token_by_hash(db, token_hash)
        now = _utcnow()

        if token_row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token.",
            )

        # Replay attack detection: reusing an already-rotated/revoked refresh token kills the family
        if token_row.revoked_at is not None:
            revoked_count = identity_repo.revoke_token_family(db, token_row.token_family_id)
            user = identity_repo.get_user_by_id(db, token_row.user_id)
            identity_repo.add_audit_log(
                db,
                event_type="auth.token_reuse_detected",
                status="denied",
                detail="Revoked refresh token reused; revoked entire token family",
                actor_user_id=user.id if user else token_row.user_id,
                actor_email=user.email if user else None,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"token_family_id": token_row.token_family_id, "revoked_tokens": revoked_count},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token reuse detected. Session family revoked; please log in again.",
            )

        expires_at = _as_utc(token_row.expires_at)
        if expires_at is None or expires_at <= now:
            token_row.revoked_at = now
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token expired.",
            )

        user = identity_repo.get_user_by_id(db, token_row.user_id)
        if user is None or not user.is_active:
            identity_repo.revoke_all_user_tokens(db, token_row.user_id)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is no longer active.",
            )

        # Rotate: revoke current token and mint replacement in the same family
        token_row.revoked_at = now
        identity_repo.add_audit_log(
            db,
            event_type="auth.token_refreshed",
            status="success",
            detail="Rotated refresh token and issued fresh access JWT",
            actor_user_id=user.id,
            actor_email=user.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        return self._issue_session_tokens(db, user, ctx, token_family_id=token_row.token_family_id)

    def logout(self, db: Session, raw_refresh_token: str | None, actor: User | None, ctx: RequestContext) -> None:
        if raw_refresh_token:
            token_row = identity_repo.get_refresh_token_by_hash(db, hash_token(raw_refresh_token))
            if token_row and token_row.revoked_at is None:
                token_row.revoked_at = _utcnow()
        identity_repo.add_audit_log(
            db,
            event_type="auth.logout",
            status="success",
            detail="User logged out of current session",
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        db.commit()

    def logout_all(self, db: Session, actor: User, ctx: RequestContext) -> int:
        count = identity_repo.revoke_all_user_tokens(db, actor.id)
        identity_repo.add_audit_log(
            db,
            event_type="auth.logout_all",
            status="success",
            detail=f"Revoked {count} active session(s)",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"revoked_sessions": count},
        )
        db.commit()
        return count

    def list_my_sessions(
        self, db: Session, actor: User, current_refresh_token: str | None = None
    ) -> list[SessionOut]:
        current_hash = hash_token(current_refresh_token) if current_refresh_token else None
        rows = identity_repo.list_active_sessions(db, actor.id)
        return [
            SessionOut(
                id=row.id,
                user_agent=row.user_agent or "Unknown client",
                ip_address=row.ip_address or "Unknown",
                created_at=_as_utc(row.created_at) or _utcnow(),
                expires_at=_as_utc(row.expires_at) or _utcnow(),
                is_current=(current_hash is not None and row.token_hash == current_hash),
            )
            for row in rows
        ]

    def revoke_my_session(self, db: Session, actor: User, session_id: str, ctx: RequestContext) -> None:
        row = identity_repo.get_session_by_id(db, session_id, actor.id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
        row.revoked_at = _utcnow()
        identity_repo.add_audit_log(
            db,
            event_type="auth.session_revoked",
            status="success",
            detail="User revoked a specific active session",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"session_id": session_id},
        )
        db.commit()

    def change_my_password(
        self, db: Session, actor: User, current_password: str, new_password: str, ctx: RequestContext
    ) -> None:
        if not verify_password(current_password, actor.password_hash):
            identity_repo.add_audit_log(
                db,
                event_type="auth.password_change_failed",
                status="failure",
                detail="Incorrect current password supplied",
                actor_user_id=actor.id,
                actor_email=actor.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect.",
            )

        policy_error = validate_password_strength(new_password)
        if policy_error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=policy_error)

        actor.password_hash = hash_password(new_password)
        revoked = identity_repo.revoke_all_user_tokens(db, actor.id)
        identity_repo.add_audit_log(
            db,
            event_type="auth.password_changed",
            status="success",
            detail="User changed own password and revoked active sessions",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"revoked_sessions": revoked},
        )
        db.commit()

    def update_my_privacy(
        self, db: Session, actor: User, payload: PrivacySettingsUpdate, ctx: RequestContext
    ) -> PrivacySettingsOut:
        setting = identity_repo.get_or_create_privacy(db, actor.id)
        changes: dict[str, bool] = {}
        for field_name in (
            "timesheet_suggestions_enabled",
            "calendar_enabled",
            "github_enabled",
            "jira_enabled",
            "share_activity_titles_with_manager",
        ):
            value = getattr(payload, field_name)
            if value is not None:
                setattr(setting, field_name, value)
                changes[field_name] = value

        identity_repo.add_audit_log(
            db,
            event_type="privacy.updated",
            status="success",
            detail="Updated personal activity & suggestion privacy settings",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=changes,
        )
        db.commit()
        db.refresh(setting)
        return PrivacySettingsOut.model_validate(setting)

    # ---------- Surge Organizational Hierarchy Validation ----------

    def _validate_hierarchy_rules(
        self,
        db: Session,
        department: Department,
        role: UserRole,
        *,
        exclude_user_id: str | None = None,
    ) -> str | None:
        """
        Enforces Surge's exact 7-unit hierarchy invariants:
        - Leadership department ONLY holds 'leadership' role (no manager, no employees).
        - Non-leadership departments ONLY hold 'manager' or 'employee'.
        - Each non-leadership department has at most 1 active Department Manager.
        - Returns the manager_id that should be assigned to the user.
        """
        if department.code == DepartmentCode.LEADERSHIP.value:
            if role != UserRole.LEADERSHIP:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Leadership department only accepts 'leadership' role accounts (no manager or standard employees).",
                )
            return None

        if role == UserRole.LEADERSHIP:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only the Leadership department may hold the 'leadership' role.",
            )

        existing_manager = identity_repo.get_department_manager(db, department.id)
        if role == UserRole.MANAGER:
            if existing_manager and existing_manager.id != exclude_user_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"{department.name} already has an active Department Manager ({existing_manager.full_name}). Reassign or deactivate them first.",
                )
            return None

        # Employee answers directly to their department's manager
        return existing_manager.id if existing_manager else None

    def _sync_department_employee_managers(self, db: Session, department_id: str) -> None:
        """Keeps all employees in a department aligned with its current active manager."""
        active_manager = identity_repo.get_department_manager(db, department_id)
        manager_id = active_manager.id if active_manager else None
        employees = [
            u
            for u in identity_repo.list_users(db)
            if u.department_id == department_id and u.role == UserRole.EMPLOYEE.value
        ]
        for emp in employees:
            emp.manager_id = manager_id

    # ---------- Departments & Hierarchy Endpoints ----------

    def list_departments(self, db: Session, actor: User) -> list[DepartmentSummaryOut]:
        departments = identity_repo.list_departments(db)
        all_users = identity_repo.list_users(db, is_active=True)
        all_pms = identity_repo.list_pm_elevations(db, active_only=True)

        # Department Managers & Employees only see summary stats for their own department (or full for IT/HR/Leadership)
        visible_depts = departments
        if not (self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)):
            visible_depts = [d for d in departments if d.id == actor.department_id]

        summaries: list[DepartmentSummaryOut] = []
        for dept in visible_depts:
            dept_users = [u for u in all_users if u.department_id == dept.id]
            mgr = next((u for u in dept_users if u.role == UserRole.MANAGER.value), None)
            emp_count = sum(1 for u in dept_users if u.role != UserRole.MANAGER.value)
            pm_count = sum(1 for p in all_pms if p.department_id == dept.id)
            total_hours = sum(u.weekly_capacity_hours for u in dept_users)
            summaries.append(
                DepartmentSummaryOut(
                    id=dept.id,
                    code=DepartmentCode(dept.code),
                    name=dept.name,
                    kind=DepartmentKind(dept.kind),
                    has_manager=dept.has_manager,
                    description=dept.description,
                    manager_id=mgr.id if mgr else None,
                    manager_name=mgr.full_name if mgr else None,
                    manager_email=mgr.email if mgr else None,
                    active_employee_count=emp_count,
                    active_pm_count=pm_count,
                    total_contracted_hours=round(total_hours, 1),
                )
            )
        return summaries

    def get_department_hierarchy(
        self, db: Session, actor: User, department_code: str, ctx: RequestContext
    ) -> DepartmentHierarchyOut:
        dept = identity_repo.get_department_by_code(db, department_code)
        if dept is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

        if not (self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)):
            if actor.department_id != dept.id:
                self._deny(
                    db,
                    actor,
                    ctx,
                    f"Cross-department access denied for department '{dept.name}'.",
                    metadata={"requested_department": department_code},
                )

        summary = next(
            (s for s in self.list_departments(db, actor) if s.code.value == department_code),
            None,
        )
        assert summary is not None
        users = identity_repo.list_users(db, department_code=department_code)
        mgr = next((u for u in users if u.role == UserRole.MANAGER.value and u.is_active), None)
        members = [u for u in users if u.id != (mgr.id if mgr else None)]
        pms = identity_repo.list_pm_elevations(db, department_id=dept.id, active_only=True)

        return DepartmentHierarchyOut(
            department=summary,
            manager=self.serialize_user(mgr) if mgr else None,
            members=[self.serialize_user(m) for m in members],
            active_pm_elevations=[self.serialize_pm_elevation(p) for p in pms],
        )

    # ---------- User Management Portal (IT & HR + Dept Manager Scoped View) ----------

    def list_users(
        self,
        db: Session,
        actor: User,
        ctx: RequestContext,
        *,
        department_code: str | None = None,
        role: str | None = None,
        employment_type: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
    ) -> list[UserOut]:
        full_access = self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)
        if full_access:
            effective_dept = department_code
        elif self.is_department_manager(actor):
            if department_code and department_code != actor.department.code:
                self._deny(
                    db,
                    actor,
                    ctx,
                    "Department Managers can only view staff in their own department.",
                    metadata={"requested_department": department_code},
                )
            effective_dept = actor.department.code
        else:
            # Standard employees only see themselves (and their manager via /me)
            self._deny(
                db,
                actor,
                ctx,
                "Directory listing is restricted to IT, HR, Leadership, and Department Managers.",
            )

        users = identity_repo.list_users(
            db,
            department_code=effective_dept,
            role=role,
            employment_type=employment_type,
            is_active=is_active,
            search=search,
        )
        return [self.serialize_user(u) for u in users]

    def create_user(
        self, db: Session, actor: User, payload: UserCreateRequest, ctx: RequestContext
    ) -> UserOut:
        self._deny(
            db,
            actor,
            ctx,
            "Direct account creation is disabled. HR must submit an onboarding request to IT for approval.",
            metadata={"attempted_email": payload.email},
        )
        raise AssertionError("Unreachable")

    def update_user(
        self, db: Session, actor: User, user_id: str, payload: UserUpdateRequest, ctx: RequestContext
    ) -> UserOut:
        if not self.is_hr(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only HR may edit user profile, role, department, and contract details.",
                target_user_id=user_id,
            )

        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        old_department_id = user.department_id
        old_role = user.role
        target_dept = user.department
        if payload.department_code is not None:
            found_dept = identity_repo.get_department_by_code(db, payload.department_code.value)
            if found_dept is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")
            target_dept = found_dept

        target_role = payload.role if payload.role is not None else UserRole(user.role)
        new_manager_id = self._validate_hierarchy_rules(
            db, target_dept, target_role, exclude_user_id=user.id
        )

        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
        if payload.job_title is not None:
            user.job_title = payload.job_title.strip()

        if payload.employment_type is not None:
            user.employment_type = payload.employment_type.value
            defaults = EMPLOYMENT_CONTRACT_DEFAULTS[payload.employment_type]
            if payload.weekly_capacity_hours is None:
                user.weekly_capacity_hours = float(defaults["weekly_capacity_hours"])
            if payload.paid_leave_eligible is None:
                user.paid_leave_eligible = bool(defaults["paid_leave_eligible"])

        if payload.weekly_capacity_hours is not None:
            user.weekly_capacity_hours = payload.weekly_capacity_hours
        if payload.paid_leave_eligible is not None:
            user.paid_leave_eligible = payload.paid_leave_eligible
        if payload.contract_start_date is not None:
            user.contract_start_date = payload.contract_start_date
        if payload.contract_end_date is not None:
            user.contract_end_date = payload.contract_end_date

        user.department_id = target_dept.id
        user.role = target_role.value
        user.manager_id = new_manager_id

        # If moving departments or no longer an employee, revoke any old-department PM elevations
        if old_department_id != target_dept.id or target_role != UserRole.EMPLOYEE:
            for elev in user.pm_elevations:
                if elev.is_active:
                    elev.is_active = False
                    elev.revoked_at = _utcnow()
                    elev.revoked_by_user_id = actor.id

        db.flush()
        if old_role == UserRole.MANAGER.value or target_role == UserRole.MANAGER:
            self._sync_department_employee_managers(db, old_department_id)
            if target_dept.id != old_department_id:
                self._sync_department_employee_managers(db, target_dept.id)

        identity_repo.add_audit_log(
            db,
            event_type="user.updated",
            status="success",
            detail=f"Updated account details for {user.email}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=user.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "department": target_dept.code,
                "role": user.role,
                "employment_type": user.employment_type,
                "weekly_capacity_hours": user.weekly_capacity_hours,
            },
        )
        db.commit()
        updated = identity_repo.get_user_by_id(db, user.id)
        assert updated is not None
        return self.serialize_user(updated)

    def update_user_status(
        self, db: Session, actor: User, user_id: str, payload: UserStatusRequest, ctx: RequestContext
    ) -> UserOut:
        if payload.action != "unlock":
            self._deny(
                db,
                actor,
                ctx,
                "Direct account deactivation or reactivation is disabled. HR must submit a request to IT for approval.",
                target_user_id=user_id,
                metadata={"attempted_action": payload.action},
            )

        if not self.is_it(actor):
            self._deny(db, actor, ctx, "Only IT may unlock locked accounts.", target_user_id=user_id)

        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        user.failed_login_attempts = 0
        user.locked_until = None
        identity_repo.add_audit_log(
            db,
            event_type="user.unlocked",
            status="success",
            detail=f"IT unlocked {user.email}: {payload.reason}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=user.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"reason": payload.reason},
        )
        db.commit()

        refreshed = identity_repo.get_user_by_id(db, user.id)
        assert refreshed is not None
        return self.serialize_user(refreshed)

    # ---------- HR -> IT Dual-Control Account Requests ----------

    def serialize_account_request(self, req: AccountRequest) -> AccountRequestOut:
        return AccountRequestOut(
            id=req.id,
            request_type=AccountRequestType(req.request_type),
            status=AccountRequestStatus(req.status),
            requested_by_user_id=req.requested_by_user_id,
            requested_by_name=req.requested_by.full_name,
            requested_by_email=req.requested_by.email,
            reviewed_by_user_id=req.reviewed_by_user_id,
            reviewed_by_name=req.reviewed_by.full_name if req.reviewed_by else None,
            target_user_id=req.target_user_id,
            target_user_name=req.target_user.full_name if req.target_user else None,
            target_user_email=req.target_user.email if req.target_user else None,
            payload_json=req.payload_json or {},
            reason=req.reason,
            review_note=req.review_note or "",
            created_at=_as_utc(req.created_at) or _utcnow(),
            reviewed_at=_as_utc(req.reviewed_at),
        )

    def list_account_requests(
        self,
        db: Session,
        actor: User,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
        request_type: str | None = None,
    ) -> list[AccountRequestOut]:
        if not (self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)):
            self._deny(
                db,
                actor,
                ctx,
                "Account provisioning & deactivation requests are restricted to HR, IT, and Leadership.",
            )
        rows = identity_repo.list_account_requests(
            db, status_filter=status_filter, request_type=request_type
        )
        return [self.serialize_account_request(r) for r in rows]

    def submit_onboarding_request(
        self, db: Session, actor: User, payload: OnboardingRequestCreate, ctx: RequestContext
    ) -> AccountRequestOut:
        if not self.is_hr(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only HR may submit onboarding account requests to IT.",
                metadata={"attempted_email": payload.email},
            )

        normalized_email = payload.email.strip().lower()
        if identity_repo.get_user_by_email(db, normalized_email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email address already exists.",
            )
        if identity_repo.find_pending_onboarding_by_email(db, normalized_email):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A pending onboarding request already exists for this email address.",
            )

        department = identity_repo.get_department_by_code(db, payload.department_code.value)
        if department is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

        # Validate Surge hierarchy invariants before sending to IT
        self._validate_hierarchy_rules(db, department, payload.role)

        defaults = EMPLOYMENT_CONTRACT_DEFAULTS[payload.employment_type]
        weekly_hours = (
            payload.weekly_capacity_hours
            if payload.weekly_capacity_hours is not None
            else float(defaults["weekly_capacity_hours"])
        )
        paid_leave = (
            payload.paid_leave_eligible
            if payload.paid_leave_eligible is not None
            else bool(defaults["paid_leave_eligible"])
        )

        req_payload = {
            "email": normalized_email,
            "full_name": payload.full_name.strip(),
            "role": payload.role.value,
            "department_code": department.code,
            "department_name": department.name,
            "job_title": payload.job_title.strip(),
            "employment_type": payload.employment_type.value,
            "weekly_capacity_hours": weekly_hours,
            "paid_leave_eligible": paid_leave,
            "contract_start_date": payload.contract_start_date.isoformat() if payload.contract_start_date else None,
            "contract_end_date": payload.contract_end_date.isoformat() if payload.contract_end_date else None,
        }

        req = AccountRequest(
            request_type=AccountRequestType.ONBOARDING.value,
            status=AccountRequestStatus.PENDING.value,
            requested_by_user_id=actor.id,
            payload_json=req_payload,
            reason=payload.reason.strip(),
        )
        db.add(req)
        db.flush()

        identity_repo.add_audit_log(
            db,
            event_type="account_request.onboarding_submitted",
            status="success",
            detail=f"HR requested new account for {normalized_email} ({department.name} • {payload.role.value})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"request_id": req.id, **req_payload},
        )
        db.commit()
        loaded = identity_repo.get_account_request(db, req.id)
        assert loaded is not None
        return self.serialize_account_request(loaded)

    def submit_lifecycle_request(
        self, db: Session, actor: User, payload: LifecycleRequestCreate, ctx: RequestContext
    ) -> AccountRequestOut:
        if not self.is_hr(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only HR may submit account deactivation or reactivation requests to IT.",
                target_user_id=payload.target_user_id,
            )

        if payload.request_type not in (
            AccountRequestType.DEACTIVATION,
            AccountRequestType.REACTIVATION,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Lifecycle request_type must be 'deactivation' or 'reactivation'.",
            )

        target = identity_repo.get_user_by_id(db, payload.target_user_id)
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

        if payload.request_type == AccountRequestType.DEACTIVATION:
            if target.id == actor.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="You cannot request deactivation of your own active account.",
                )
            if not target.is_active:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This account is already deactivated.",
                )
        else:
            if target.is_active:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This account is already active.",
                )

        if identity_repo.find_pending_lifecycle_for_user(db, target.id, payload.request_type.value):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A pending {payload.request_type.value} request already exists for {target.full_name}.",
            )

        req = AccountRequest(
            request_type=payload.request_type.value,
            status=AccountRequestStatus.PENDING.value,
            requested_by_user_id=actor.id,
            target_user_id=target.id,
            payload_json={
                "email": target.email,
                "full_name": target.full_name,
                "department_code": target.department.code,
                "department_name": target.department.name,
                "role": target.role,
            },
            reason=payload.reason.strip(),
        )
        db.add(req)
        db.flush()

        identity_repo.add_audit_log(
            db,
            event_type=f"account_request.{payload.request_type.value}_submitted",
            status="success",
            detail=f"HR requested {payload.request_type.value} for {target.email}: {req.reason}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"request_id": req.id, "reason": req.reason},
        )
        db.commit()
        loaded = identity_repo.get_account_request(db, req.id)
        assert loaded is not None
        return self.serialize_account_request(loaded)

    def cancel_account_request(
        self, db: Session, actor: User, request_id: str, ctx: RequestContext
    ) -> AccountRequestOut:
        if not self.is_hr(actor):
            self._deny(db, actor, ctx, "Only HR may cancel pending account requests.")

        req = identity_repo.get_account_request(db, request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account request not found.")
        if req.status != AccountRequestStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only pending requests can be cancelled.",
            )

        req.status = AccountRequestStatus.CANCELLED.value
        req.reviewed_at = _utcnow()
        identity_repo.add_audit_log(
            db,
            event_type="account_request.cancelled",
            status="success",
            detail=f"HR cancelled pending {req.request_type} request ({req.id})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=req.target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"request_id": req.id},
        )
        db.commit()
        loaded = identity_repo.get_account_request(db, req.id)
        assert loaded is not None
        return self.serialize_account_request(loaded)

    def review_account_request(
        self, db: Session, actor: User, request_id: str, payload: AccountRequestReview, ctx: RequestContext
    ) -> AccountRequestOut:
        if not self.is_it(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only IT may approve or reject HR account requests.",
                metadata={"request_id": request_id},
            )

        req = identity_repo.get_account_request(db, request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account request not found.")
        if req.status != AccountRequestStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This request has already been {req.status}.",
            )

        now = _utcnow()
        review_note = payload.review_note.strip()

        if payload.decision == "reject":
            if len(review_note) < 3:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A review note (min 3 characters) is required when rejecting a request.",
                )
            req.status = AccountRequestStatus.REJECTED.value
            req.reviewed_by_user_id = actor.id
            req.review_note = review_note
            req.reviewed_at = now
            identity_repo.add_audit_log(
                db,
                event_type="account_request.rejected",
                status="success",
                detail=f"IT rejected HR {req.request_type} request: {review_note}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=req.target_user_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"request_id": req.id, "requested_by": req.requested_by.email, "review_note": review_note},
            )
            db.commit()
            loaded = identity_repo.get_account_request(db, req.id)
            assert loaded is not None
            return self.serialize_account_request(loaded)

        # ---- Decision == "approve": execute using HR's source-of-truth details ----
        if req.request_type == AccountRequestType.ONBOARDING.value:
            if not payload.initial_password:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="IT must set an initial temporary password to approve an onboarding request.",
                )
            pw_err = validate_password_strength(payload.initial_password)
            if pw_err:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=pw_err)

            data = req.payload_json or {}
            email = str(data.get("email", "")).strip().lower()
            if identity_repo.get_user_by_email(db, email):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An account with this email already exists.",
                )
            dept = identity_repo.get_department_by_code(db, str(data.get("department_code", "")))
            if dept is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found.")

            role_enum = UserRole(str(data["role"]))
            manager_id = self._validate_hierarchy_rules(db, dept, role_enum)

            start_date_raw = data.get("contract_start_date")
            end_date_raw = data.get("contract_end_date")
            user = User(
                email=email,
                full_name=str(data["full_name"]),
                password_hash=hash_password(payload.initial_password),
                role=role_enum.value,
                department_id=dept.id,
                job_title=str(data.get("job_title", "")),
                employment_type=str(data.get("employment_type", EmploymentType.FULL_TIME.value)),
                weekly_capacity_hours=float(data.get("weekly_capacity_hours", 40.0)),
                paid_leave_eligible=bool(data.get("paid_leave_eligible", True)),
                contract_start_date=date.fromisoformat(start_date_raw) if start_date_raw else None,
                contract_end_date=date.fromisoformat(end_date_raw) if end_date_raw else None,
                manager_id=manager_id,
                is_active=True,
            )
            db.add(user)
            db.flush()
            db.add(UserPrivacySetting(user_id=user.id))

            if role_enum == UserRole.MANAGER:
                self._sync_department_employee_managers(db, dept.id)

            req.status = AccountRequestStatus.APPROVED.value
            req.reviewed_by_user_id = actor.id
            req.target_user_id = user.id
            req.review_note = review_note or "Approved and provisioned by IT"
            req.reviewed_at = now

            identity_repo.add_audit_log(
                db,
                event_type="user.created",
                status="success",
                detail=f"IT approved HR onboarding request and created {user.email} ({dept.name} • {user.role})",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=user.id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "request_id": req.id,
                    "requested_by_hr": req.requested_by.email,
                    "department": dept.code,
                    "role": user.role,
                    "employment_type": user.employment_type,
                    "weekly_capacity_hours": user.weekly_capacity_hours,
                },
            )
            db.commit()

        elif req.request_type == AccountRequestType.DEACTIVATION.value:
            target = identity_repo.get_user_by_id(db, req.target_user_id or "")
            if target is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")
            if target.id == actor.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="An IT reviewer cannot approve deactivation of their own active account.",
                )

            target.is_active = False
            revoked_sessions = identity_repo.revoke_all_user_tokens(db, target.id)
            for elev in target.pm_elevations:
                if elev.is_active:
                    elev.is_active = False
                    elev.revoked_at = now
                    elev.revoked_by_user_id = actor.id
            if target.role == UserRole.MANAGER.value:
                db.flush()
                self._sync_department_employee_managers(db, target.department_id)

            req.status = AccountRequestStatus.APPROVED.value
            req.reviewed_by_user_id = actor.id
            req.review_note = review_note or "Approved and deactivated by IT"
            req.reviewed_at = now

            identity_repo.add_audit_log(
                db,
                event_type="user.deactivated",
                status="success",
                detail=f"IT approved HR deactivation request for {target.email}: {req.reason}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=target.id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "request_id": req.id,
                    "requested_by_hr": req.requested_by.email,
                    "reason": req.reason,
                    "revoked_sessions": revoked_sessions,
                },
            )
            db.commit()
            event_bus.publish(
                DomainEvent(
                    name="identity.user_deactivated",
                    payload={"user_id": target.id, "department_code": target.department.code},
                )
            )

        elif req.request_type == AccountRequestType.REACTIVATION.value:
            target = identity_repo.get_user_by_id(db, req.target_user_id or "")
            if target is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

            if target.role == UserRole.MANAGER.value:
                self._validate_hierarchy_rules(
                    db, target.department, UserRole.MANAGER, exclude_user_id=target.id
                )
            target.is_active = True
            target.failed_login_attempts = 0
            target.locked_until = None
            db.flush()
            if target.role == UserRole.MANAGER.value:
                self._sync_department_employee_managers(db, target.department_id)
            elif target.role == UserRole.EMPLOYEE.value:
                mgr = identity_repo.get_department_manager(db, target.department_id)
                target.manager_id = mgr.id if mgr else None

            req.status = AccountRequestStatus.APPROVED.value
            req.reviewed_by_user_id = actor.id
            req.review_note = review_note or "Approved and reactivated by IT"
            req.reviewed_at = now

            identity_repo.add_audit_log(
                db,
                event_type="user.activated",
                status="success",
                detail=f"IT approved HR reactivation request for {target.email}: {req.reason}",
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=target.id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "request_id": req.id,
                    "requested_by_hr": req.requested_by.email,
                    "reason": req.reason,
                },
            )
            db.commit()

        loaded = identity_repo.get_account_request(db, req.id)
        assert loaded is not None
        return self.serialize_account_request(loaded)

    def reset_user_password(
        self,
        db: Session,
        actor: User,
        user_id: str,
        new_password: str,
        reason: str,
        ctx: RequestContext,
    ) -> dict:
        if not self.is_it(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only IT staff may perform administrative password resets.",
                target_user_id=user_id,
            )

        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

        policy_error = validate_password_strength(new_password)
        if policy_error:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=policy_error)

        user.password_hash = hash_password(new_password)
        user.failed_login_attempts = 0
        user.locked_until = None
        revoked = identity_repo.revoke_all_user_tokens(db, user.id)
        identity_repo.add_audit_log(
            db,
            event_type="user.password_reset",
            status="success",
            detail=f"IT reset password for {user.email}: {reason}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=user.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"reason": reason, "revoked_sessions": revoked},
        )
        db.commit()
        return {"message": f"Password reset for {user.email}. {revoked} active session(s) revoked."}

    def revoke_user_sessions_by_it(
        self, db: Session, actor: User, user_id: str, ctx: RequestContext
    ) -> dict:
        if not self.is_it(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only IT staff may force-revoke another user's sessions.",
                target_user_id=user_id,
            )
        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        revoked = identity_repo.revoke_all_user_tokens(db, user.id)
        identity_repo.add_audit_log(
            db,
            event_type="user.sessions_force_revoked",
            status="success",
            detail=f"IT force-revoked {revoked} session(s) for {user.email}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=user.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"revoked_sessions": revoked},
        )
        db.commit()
        return {"revoked_sessions": revoked}

    # ---------- Project Manager Elevations (Manager-Granted, Department-Scoped) ----------

    def list_pm_elevations(
        self, db: Session, actor: User, active_only: bool = True
    ) -> list[PmElevationOut]:
        if self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor):
            rows = identity_repo.list_pm_elevations(db, active_only=active_only)
        elif self.is_department_manager(actor):
            rows = identity_repo.list_pm_elevations(
                db, department_id=actor.department_id, active_only=active_only
            )
        else:
            rows = identity_repo.list_pm_elevations(db, user_id=actor.id, active_only=active_only)
        return [self.serialize_pm_elevation(r) for r in rows]

    def grant_pm_elevation(
        self, db: Session, actor: User, payload: PmElevationCreate, ctx: RequestContext
    ) -> PmElevationOut:
        if not self.is_sector_manager(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only Sector Managers (Design, Marketing, Technology, Robotics) may grant Project Manager elevation.",
                target_user_id=payload.user_id,
            )

        target = identity_repo.get_user_by_id(db, payload.user_id)
        if target is None or not target.is_active:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active employee not found.")

        if target.department_id != actor.department_id:
            self._deny(
                db,
                actor,
                ctx,
                f"Department Managers can only elevate employees within their own department ({actor.department.name}).",
                target_user_id=target.id,
                metadata={
                    "actor_department": actor.department.code,
                    "target_department": target.department.code,
                },
            )

        if target.role != UserRole.EMPLOYEE.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only employees in the department can be elevated to Project Manager.",
            )

        scope_code = payload.project_scope_code.strip().upper()
        existing = [
            e
            for e in target.pm_elevations
            if e.is_active and e.project_scope_code.upper() == scope_code
        ]
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{target.full_name} already holds active PM elevation for '{scope_code}'.",
            )

        elevation = PmElevation(
            user_id=target.id,
            department_id=actor.department_id,
            granted_by_manager_id=actor.id,
            project_scope_code=scope_code,
            project_scope_name=payload.project_scope_name.strip(),
            project_id=payload.project_id,
            is_active=True,
        )
        db.add(elevation)
        db.flush()

        identity_repo.add_audit_log(
            db,
            event_type="pm_elevation.granted",
            status="success",
            detail=f"Granted PM elevation to {target.email} for {scope_code} ({elevation.project_scope_name})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "elevation_id": elevation.id,
                "department": actor.department.code,
                "project_scope_code": scope_code,
                "project_scope_name": elevation.project_scope_name,
            },
        )
        db.commit()

        event_bus.publish(
            DomainEvent(
                name="identity.pm_elevation_granted",
                payload={
                    "elevation_id": elevation.id,
                    "user_id": target.id,
                    "department_code": actor.department.code,
                    "project_scope_code": scope_code,
                },
            )
        )
        loaded = identity_repo.get_pm_elevation(db, elevation.id)
        assert loaded is not None
        return self.serialize_pm_elevation(loaded)

    def revoke_pm_elevation(
        self, db: Session, actor: User, elevation_id: str, ctx: RequestContext
    ) -> PmElevationOut:
        if not self.is_sector_manager(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only Sector Managers (Design, Marketing, Technology, Robotics) may revoke Project Manager elevation.",
            )

        elevation = identity_repo.get_pm_elevation(db, elevation_id)
        if elevation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PM elevation not found.")

        if elevation.department_id != actor.department_id:
            self._deny(
                db,
                actor,
                ctx,
                "You can only revoke Project Manager elevations within your own department.",
                target_user_id=elevation.user_id,
            )

        elevation.is_active = False
        elevation.revoked_at = _utcnow()
        elevation.revoked_by_user_id = actor.id

        identity_repo.add_audit_log(
            db,
            event_type="pm_elevation.revoked",
            status="success",
            detail=f"Revoked PM elevation for {elevation.user.email} ({elevation.project_scope_code})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=elevation.user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"elevation_id": elevation.id, "project_scope_code": elevation.project_scope_code},
        )
        db.commit()
        event_bus.publish(
            DomainEvent(
                name="identity.pm_elevation_revoked",
                payload={"elevation_id": elevation.id, "user_id": elevation.user_id},
            )
        )
        loaded = identity_repo.get_pm_elevation(db, elevation.id)
        assert loaded is not None
        return self.serialize_pm_elevation(loaded)

    # ---------- Security Audit Logs ----------

    def list_audit_logs(
        self,
        db: Session,
        actor: User,
        ctx: RequestContext,
        *,
        event_type: str | None = None,
        status_filter: str | None = None,
        actor_email: str | None = None,
        limit: int = 100,
    ) -> list[AuditLogOut]:
        if not (self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)):
            self._deny(
                db,
                actor,
                ctx,
                "Security Audit Logs are restricted to IT, HR, and Leadership.",
            )
        rows = identity_repo.list_audit_logs(
            db,
            event_type=event_type,
            status=status_filter,
            actor_email=actor_email,
            limit=min(max(limit, 1), 250),
        )
        return [
            AuditLogOut(
                id=r.id,
                event_type=r.event_type,
                actor_user_id=r.actor_user_id,
                actor_email=r.actor_email,
                target_user_id=r.target_user_id,
                ip_address=r.ip_address,
                user_agent=r.user_agent,
                status=r.status,
                detail=r.detail,
                metadata_json=r.metadata_json or {},
                created_at=_as_utc(r.created_at) or _utcnow(),
            )
            for r in rows
        ]


identity_service = IdentityService()
