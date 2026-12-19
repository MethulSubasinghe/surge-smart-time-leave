import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import HTTPException, status
import jwt
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.events import DomainEvent, event_bus
from app.core.security import (
    create_access_token,
    create_oauth_state_token,
    generate_exchange_code,
    generate_refresh_token,
    hash_token,
    verify_oauth_state_token,
)
from app.modules.identity.google_oauth import google_oauth_client
from app.modules.identity.models import (
    AccountRequest,
    AccountRequestStatus,
    AccountRequestType,
    Department,
    DepartmentCode,
    DepartmentKind,
    EMPLOYMENT_CONTRACT_DEFAULTS,
    EmploymentType,
    OAuthExchangeCode,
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
    GoogleAuthConfigOut,
    LifecycleRequestCreate,
    OnboardingRequestCreate,
    PrivacySettingsOut,
    PrivacySettingsUpdate,
    ProvisionWorktoolsRequest,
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
    Core business logic for Surge's Identity, Hierarchy, Security, RBAC, and IT Account Provisioning.
    """

    def __init__(self) -> None:
        self._org_worktool_provisioner: Callable[..., Any] | None = None
        self._org_worktool_deprovisioner: Callable[..., Any] | None = None
        self._user_deactivated_cleanups: list[Callable[[Session, str, str], int]] = []

    def register_org_worktool_provisioner(self, provisioner: Callable[..., Any]) -> None:
        """Registered by main.py from modules/integrations to keep strict module boundaries."""
        self._org_worktool_provisioner = provisioner

    def register_org_worktool_deprovisioner(self, deprovisioner: Callable[..., Any]) -> None:
        """Registered by main.py from modules/integrations to keep strict module boundaries."""
        self._org_worktool_deprovisioner = deprovisioner

    def register_user_deactivated_cleanup(
        self, cleanup_fn: Callable[[Session, str, str], int]
    ) -> None:
        """Registered by main.py from downstream modules to clean up records on termination."""
        if cleanup_fn not in self._user_deactivated_cleanups:
            self._user_deactivated_cleanups.append(cleanup_fn)

    def _run_org_worktool_provisioning(
        self,
        db: Session,
        *,
        email: str,
        full_name: str,
        link_jira_site: bool,
        link_github_org: bool,
        github_username: str,
    ) -> dict[str, Any]:
        if self._org_worktool_provisioner is not None:
            outcome = self._org_worktool_provisioner(
                db,
                email=email,
                full_name=full_name,
                link_jira_site=link_jira_site,
                link_github_org=link_github_org,
                github_username=github_username,
            )
            return {
                "jira_linked": bool(outcome.jira_linked),
                "jira_account_id": str(outcome.jira_account_id or ""),
                "jira_status": str(outcome.jira_status),
                "jira_detail": str(outcome.jira_detail),
                "github_linked": bool(outcome.github_linked),
                "github_username": str(outcome.github_username or ""),
                "github_status": str(outcome.github_status),
                "github_detail": str(outcome.github_detail),
            }
        return {
            "jira_linked": bool(link_jira_site),
            "jira_account_id": "",
            "jira_status": "manual_verified" if link_jira_site else "skipped",
            "jira_detail": "Marked linked to Jira site." if link_jira_site else "Skipped.",
            "github_linked": bool(link_github_org),
            "github_username": github_username.strip().lstrip("@"),
            "github_status": "manual_verified" if link_github_org else "skipped",
            "github_detail": "Marked linked to GitHub org." if link_github_org else "Skipped.",
        }

    def _run_org_worktool_deprovisioning(
        self,
        db: Session,
        *,
        email: str,
        jira_account_id: str,
        github_username: str,
        unlink_jira_site: bool,
        unlink_github_org: bool,
    ) -> dict[str, Any]:
        if self._org_worktool_deprovisioner is not None:
            outcome = self._org_worktool_deprovisioner(
                db,
                email=email,
                jira_account_id=jira_account_id,
                github_username=github_username,
                unlink_jira_site=unlink_jira_site,
                unlink_github_org=unlink_github_org,
            )
            return {
                "jira_unlinked": bool(outcome.jira_unlinked),
                "jira_status": str(outcome.jira_status),
                "jira_detail": str(outcome.jira_detail),
                "github_unlinked": bool(outcome.github_unlinked),
                "github_status": str(outcome.github_status),
                "github_detail": str(outcome.github_detail),
            }
        return {
            "jira_unlinked": bool(unlink_jira_site),
            "jira_status": "manual_verified" if unlink_jira_site else "skipped",
            "jira_detail": "Marked unlinked from Jira site." if unlink_jira_site else "Skipped.",
            "github_unlinked": bool(unlink_github_org),
            "github_status": "manual_verified" if unlink_github_org else "skipped",
            "github_detail": "Marked unlinked from GitHub org." if unlink_github_org else "Skipped.",
        }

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

    def is_project_manager(self, user: User) -> bool:
        return user.role == UserRole.PROJECT_MANAGER.value

    def compute_capabilities(self, user: User) -> UserCapabilities:
        it = self.is_it(user)
        hr = self.is_hr(user)
        leadership = self.is_leadership(user)
        sector_mgr = self.is_sector_manager(user)
        is_pm = self.is_project_manager(user)
        return UserCapabilities(
            can_manage_users=it or hr,
            can_edit_users=hr,
            can_submit_account_requests=hr,
            can_review_account_requests=it,
            can_run_security_ops=it,
            can_manage_integrations=it,
            can_view_audit_logs=it or hr or leadership,
            can_view_full_directory=it or hr or leadership,
            can_export_payroll=hr,
            is_project_manager=is_pm,
            can_import_jira_projects=sector_mgr,
            can_view_projects=leadership or sector_mgr or is_pm,
            can_approve_timesheets=is_pm or self.is_department_manager(user) or leadership,
        )

    def serialize_user(self, user: User, *, include_privacy: bool = False) -> UserOut:
        now = _utcnow()
        locked_until = _as_utc(user.locked_until)
        is_locked = bool(locked_until and locked_until > now)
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
            auth_provider=user.auth_provider or "google_sso",
            google_linked=bool(user.google_sub),
            avatar_url=user.avatar_url or "",
            jira_site_linked=bool(user.jira_site_linked),
            jira_account_id=user.jira_account_id or "",
            github_org_linked=bool(user.github_org_linked),
            github_username=user.github_username or "",
            last_login_at=_as_utc(user.last_login_at),
            created_at=_as_utc(user.created_at) or now,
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

    def get_google_auth_config(self) -> GoogleAuthConfigOut:
        settings = get_settings()
        allowed = settings.google_allowed_domain_list
        return GoogleAuthConfigOut(
            configured=google_oauth_client.is_configured(),
            redirect_uri=settings.google_oauth_redirect_uri,
            allowed_domains=allowed,
            personal_accounts_allowed=len(allowed) == 0,
        )

    def start_google_login(self) -> str:
        state = create_oauth_state_token()
        return google_oauth_client.build_authorization_url(state)

    def handle_google_callback(
        self,
        db: Session,
        *,
        code: str | None,
        state: str | None,
        oauth_error: str | None,
        ctx: RequestContext,
    ) -> str:
        """
        Verifies Google OAuth callback, enforces Surge provisioning & active/lock state,
        binds Google identity (google_sub), and issues a single-use exchange code.
        """
        if oauth_error:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_login_denied",
                status="denied",
                detail=f"Google sign-in cancelled or denied: {oauth_error}",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"oauth_error": oauth_error},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google sign-in was cancelled or denied.",
            )

        if not code or not state:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing Google authorization code or state parameter.",
            )

        try:
            verify_oauth_state_token(state)
        except jwt.InvalidTokenError as exc:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_state_invalid",
                status="denied",
                detail="Invalid or expired Google OAuth state token",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sign-in session expired or invalid. Please click 'Continue with Google' again.",
            ) from exc

        google_info = google_oauth_client.exchange_code_for_userinfo(code)
        if not google_info.email_verified:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_login_denied",
                status="denied",
                detail="Google account email is not verified",
                actor_email=google_info.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your Google account email must be verified before signing in.",
            )

        settings = get_settings()
        allowed_domains = settings.google_allowed_domain_list
        email_domain = google_info.email.rsplit("@", 1)[-1].lower()
        if allowed_domains and email_domain not in allowed_domains:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_domain_denied",
                status="denied",
                detail=f"Google domain '{email_domain}' is not in allowed domains",
                actor_email=google_info.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"allowed_domains": allowed_domains},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Only accounts from {', '.join(allowed_domains)} are permitted to sign in.",
            )

        user = identity_repo.get_user_by_google_sub(db, google_info.sub)
        if user is None:
            user = identity_repo.get_user_by_email(db, google_info.email)

        if user is None:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_login_denied",
                status="denied",
                detail=f"No provisioned Surge account found for Google email {google_info.email}",
                actor_email=google_info.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"No Surge account is provisioned for {google_info.email}. Contact HR or IT for access.",
            )

        if user.google_sub and user.google_sub != google_info.sub:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_sub_mismatch",
                status="denied",
                detail="Google subject identifier does not match linked Surge account",
                actor_user_id=user.id,
                actor_email=user.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Google identity mismatch for this account. Contact IT Security.",
            )

        if not user.is_active:
            identity_repo.add_audit_log(
                db,
                event_type="auth.google_login_denied",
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
                detail="This Surge account has been deactivated. Contact IT or HR.",
            )

        now = _utcnow()
        locked_until = _as_utc(user.locked_until)
        if locked_until and locked_until > now:
            remaining_mins = max(1, int((locked_until - now).total_seconds() // 60) + 1)
            identity_repo.add_audit_log(
                db,
                event_type="auth.login_blocked_locked",
                status="denied",
                detail="Google SSO login attempted while account is locked",
                actor_user_id=user.id,
                actor_email=user.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"Account is temporarily locked. Try again in ~{remaining_mins} minute(s) or contact IT.",
            )

        user.google_sub = google_info.sub
        user.auth_provider = "google_sso"
        if google_info.avatar_url:
            user.avatar_url = google_info.avatar_url[:500]
        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now

        raw_exchange_code = generate_exchange_code()
        db.add(
            OAuthExchangeCode(
                user_id=user.id,
                code_hash=hash_token(raw_exchange_code),
                expires_at=now + timedelta(seconds=60),
            )
        )
        identity_repo.add_audit_log(
            db,
            event_type="auth.google_login_success",
            status="success",
            detail="User authenticated via Google SSO",
            actor_user_id=user.id,
            actor_email=user.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"hosted_domain": google_info.hosted_domain or "personal_google"},
        )
        db.commit()
        return raw_exchange_code

    def exchange_google_code(
        self, db: Session, raw_code: str, ctx: RequestContext
    ) -> TokenResponse:
        row = identity_repo.get_oauth_exchange_code_by_hash(db, hash_token(raw_code))
        now = _utcnow()
        if row is None or row.used_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google sign-in code is invalid or has already been used.",
            )
        expires_at = _as_utc(row.expires_at)
        if expires_at is None or expires_at <= now:
            row.used_at = now
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google sign-in code has expired. Please sign in again.",
            )

        user = identity_repo.get_user_by_id(db, row.user_id)
        if user is None or not user.is_active:
            row.used_at = now
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This Surge account is inactive or no longer exists.",
            )

        row.used_at = now
        return self._issue_session_tokens(db, user, ctx)

    def login(self, db: Session, email: str, password: str, ctx: RequestContext) -> TokenResponse:
        identity_repo.add_audit_log(
            db,
            event_type="auth.password_login_blocked",
            status="denied",
            detail="Password login attempted while Google SSO-only authentication is enforced",
            actor_email=email.strip().lower(),
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password login is disabled. Please sign in with your Google account.",
        )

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
        it_email = (settings.bootstrap_it_email or "methulr.surge@gmail.com").strip().lower()
        hr_email = (settings.bootstrap_hr_email or "hr.manager@surge.global").strip().lower()
        intern_email = (settings.bootstrap_intern_email or "maya.fernando@surge.global").strip().lower()
        tech_email = (settings.bootstrap_tech_manager_email or "tech.manager@surge.global").strip().lower()
        lead_email = (settings.bootstrap_leadership_email or "elena.vance@surge.global").strip().lower()
        featured_emails = [
            (it_email, "IT Manager", "Approve HR requests, manage Worktools & Access, Audit Logs"),
            (hr_email, "HR Manager", "Submit onboarding/offboarding requests, edit profiles & Audit Logs"),
            (tech_email, "Sector Manager (Tech)", "Import Jira projects, staff sector team & manage PMs"),
            ("design.manager@surge.global", "Sector Manager (Design)", "Design sector roster, Jira projects & staffing"),
            ("alex.rivera@surge.global", "Project Manager (Tech)", "Assigned Jira projects & IT resource access requests"),
            (intern_email, "Intern (30h/wk)", "Technology intern (fixed-term, 30h/wk)"),
            ("liam.perera@surge.global", "Part-Time (20h/wk)", "Design employee (20h/wk)"),
            ("devon.silva@surge.global", "Consultant (40h/wk)", "Robotics fixed-term consultant"),
            (lead_email, "Leadership", "Executive directory, projects & security audit overview"),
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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password changes are disabled. Your Surge account authenticates exclusively via Google SSO.",
        )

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
        - Non-leadership departments hold 'manager', 'employee', and (for the 4 client sectors) 'project_manager'.
        - Each non-leadership department has at most 1 active Department Manager.
        - Employees and Project Managers answer directly to their department's active Manager.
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

        if role == UserRole.PROJECT_MANAGER and department.kind != DepartmentKind.SECTOR.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project Manager role is only available in the 4 client sectors (Design, Marketing, Technology, Robotics).",
            )

        existing_manager = identity_repo.get_department_manager(db, department.id)
        if role == UserRole.MANAGER:
            if existing_manager and existing_manager.id != exclude_user_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"{department.name} already has an active Department Manager ({existing_manager.full_name}). Reassign or deactivate them first.",
                )
            return None

        # Employees & Project Managers answer directly to their department's manager
        return existing_manager.id if existing_manager else None

    def _sync_department_employee_managers(self, db: Session, department_id: str) -> None:
        """Keeps all employees and PMs in a department aligned with its current active manager."""
        active_manager = identity_repo.get_department_manager(db, department_id)
        manager_id = active_manager.id if active_manager else None
        reports = [
            u
            for u in identity_repo.list_users(db)
            if u.department_id == department_id
            and u.role in (UserRole.EMPLOYEE.value, UserRole.PROJECT_MANAGER.value)
        ]
        for member in reports:
            member.manager_id = manager_id

    # ---------- Departments & Hierarchy Endpoints ----------

    def list_departments(self, db: Session, actor: User) -> list[DepartmentSummaryOut]:
        departments = identity_repo.list_departments(db)
        all_users = identity_repo.list_users(db, is_active=True)

        # Department Managers & Employees only see summary stats for their own department (or full for IT/HR/Leadership)
        visible_depts = departments
        if not (self.is_it(actor) or self.is_hr(actor) or self.is_leadership(actor)):
            visible_depts = [d for d in departments if d.id == actor.department_id]

        summaries: list[DepartmentSummaryOut] = []
        for dept in visible_depts:
            dept_users = [u for u in all_users if u.department_id == dept.id]
            mgr = next((u for u in dept_users if u.role == UserRole.MANAGER.value), None)
            emp_count = sum(1 for u in dept_users if u.role != UserRole.MANAGER.value)
            pm_count = sum(1 for u in dept_users if u.role == UserRole.PROJECT_MANAGER.value)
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

        return DepartmentHierarchyOut(
            department=summary,
            manager=self.serialize_user(mgr) if mgr else None,
            members=[self.serialize_user(m) for m in members],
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

        if payload.email is not None:
            normalized_email = payload.email.strip().lower()
            if normalized_email != user.email.lower():
                existing_owner = identity_repo.get_user_by_email(db, normalized_email)
                if existing_owner is not None and existing_owner.id != user.id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Another Surge account already uses this email address.",
                    )
                user.email = normalized_email
                # Reset Google subject binding so the updated Google account links cleanly on next sign-in
                user.google_sub = None
                identity_repo.revoke_all_user_tokens(db, user.id)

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
        payload = req.payload_json or {}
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
            target_user_name=(
                req.target_user.full_name
                if req.target_user
                else (str(payload.get("full_name")) if payload.get("full_name") else None)
            ),
            target_user_email=(
                req.target_user.email
                if req.target_user
                else (str(payload.get("email")) if payload.get("email") else None)
            ),
            payload_json=payload,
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

        normalized_email = payload.email.strip().lower() if payload.email else ""
        if normalized_email:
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
            detail=f"HR requested onboarding for {payload.full_name.strip()} ({department.name} • {payload.role.value})",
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
                "jira_site_linked": bool(target.jira_site_linked),
                "github_org_linked": bool(target.github_org_linked),
                "github_username": target.github_username or "",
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

        # ---- Decision == "approve": IT provisions Google account + Jira site + GitHub org ----
        if req.request_type == AccountRequestType.ONBOARDING.value:
            data = dict(req.payload_json or {})
            email = (
                payload.provisioned_email.strip().lower()
                if payload.provisioned_email
                else str(data.get("email", "")).strip().lower()
            )
            if not email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="IT must enter the created Google account email to provision this user.",
                )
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

            full_name = str(data["full_name"])
            worktool_res = self._run_org_worktool_provisioning(
                db,
                email=email,
                full_name=full_name,
                link_jira_site=payload.link_jira_site,
                link_github_org=payload.link_github_org,
                github_username=payload.github_username,
            )

            start_date_raw = data.get("contract_start_date")
            end_date_raw = data.get("contract_end_date")
            user = User(
                email=email,
                full_name=full_name,
                password_hash="!google-sso-only",
                auth_provider="google_sso",
                jira_site_linked=worktool_res["jira_linked"],
                jira_account_id=worktool_res["jira_account_id"],
                github_org_linked=worktool_res["github_linked"],
                github_username=worktool_res["github_username"],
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

            data["email"] = email
            data["provisioning"] = {
                "google_email": email,
                "jira_site_linked": worktool_res["jira_linked"],
                "jira_status": worktool_res["jira_status"],
                "jira_detail": worktool_res["jira_detail"],
                "github_org_linked": worktool_res["github_linked"],
                "github_username": worktool_res["github_username"],
                "github_status": worktool_res["github_status"],
                "github_detail": worktool_res["github_detail"],
            }
            req.payload_json = data
            req.status = AccountRequestStatus.APPROVED.value
            req.reviewed_by_user_id = actor.id
            req.target_user_id = user.id
            req.review_note = review_note or "Provisioned Google account and org worktools by IT"
            req.reviewed_at = now

            identity_repo.add_audit_log(
                db,
                event_type="user.created",
                status="success",
                detail=(
                    f"IT provisioned Google SSO account {user.email} ({dept.name} • {user.role}) "
                    f"[Jira site: {worktool_res['jira_status']}, GitHub org: {worktool_res['github_status']}]"
                ),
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
                    "auth_provider": "google_sso",
                    "employment_type": user.employment_type,
                    "weekly_capacity_hours": user.weekly_capacity_hours,
                    "jira_site_linked": worktool_res["jira_linked"],
                    "jira_status": worktool_res["jira_status"],
                    "github_org_linked": worktool_res["github_linked"],
                    "github_status": worktool_res["github_status"],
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
                    detail="An IT reviewer cannot approve termination of their own active account.",
                )

            target_id = target.id
            target_email = target.email
            target_role = target.role
            target_dept_id = target.department_id
            target_dept_code = target.department.code
            requested_by_hr_email = req.requested_by.email

            effective_gh = payload.github_username.strip().lstrip("@") or (target.github_username or "")
            deprov_res = self._run_org_worktool_deprovisioning(
                db,
                email=target_email,
                jira_account_id=target.jira_account_id or "",
                github_username=effective_gh,
                unlink_jira_site=payload.unlink_jira_site,
                unlink_github_org=payload.unlink_github_org,
            )

            revoked_sessions = identity_repo.revoke_all_user_tokens(db, target_id)
            revoked_project_grants = 0
            for cleanup_fn in self._user_deactivated_cleanups:
                revoked_project_grants += int(cleanup_fn(db, target_id, actor.id) or 0)

            data = dict(req.payload_json or {})
            data["deprovisioning"] = {
                "jira_unlinked": deprov_res["jira_unlinked"],
                "jira_status": deprov_res["jira_status"],
                "jira_detail": deprov_res["jira_detail"],
                "github_unlinked": deprov_res["github_unlinked"],
                "github_username": effective_gh,
                "github_status": deprov_res["github_status"],
                "github_detail": deprov_res["github_detail"],
                "revoked_project_grants": revoked_project_grants,
                "account_deleted": True,
            }
            req.payload_json = data
            req.status = AccountRequestStatus.APPROVED.value
            req.reviewed_by_user_id = actor.id
            req.review_note = review_note or "Approved, account deleted, and org worktool access removed by IT"
            req.reviewed_at = now

            # Permanently delete the terminated user row so the email can be reused immediately
            identity_repo.delete_user_cleanly(db, target, fallback_actor_id=actor.id)

            if target_role == UserRole.MANAGER.value:
                self._sync_department_employee_managers(db, target_dept_id)

            identity_repo.add_audit_log(
                db,
                event_type="user.deactivated",
                status="success",
                detail=(
                    f"IT approved HR termination request and deleted {target_email}: {req.reason} "
                    f"[Jira site: {deprov_res['jira_status']}, GitHub org: {deprov_res['github_status']}]"
                ),
                actor_user_id=actor.id,
                actor_email=actor.email,
                target_user_id=target_id,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={
                    "request_id": req.id,
                    "requested_by_hr": requested_by_hr_email,
                    "deleted_email": target_email,
                    "reason": req.reason,
                    "revoked_sessions": revoked_sessions,
                    "revoked_project_grants": revoked_project_grants,
                    "jira_unlinked": deprov_res["jira_unlinked"],
                    "jira_status": deprov_res["jira_status"],
                    "github_unlinked": deprov_res["github_unlinked"],
                    "github_status": deprov_res["github_status"],
                },
            )
            db.commit()
            event_bus.publish(
                DomainEvent(
                    name="identity.user_deactivated",
                    payload={"user_id": target_id, "department_code": target_dept_code},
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
            elif target.role in (UserRole.EMPLOYEE.value, UserRole.PROJECT_MANAGER.value):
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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative password resets are disabled. Authentication is managed exclusively by Google SSO.",
        )

    def provision_user_org_worktools(
        self,
        db: Session,
        actor: User,
        user_id: str,
        payload: ProvisionWorktoolsRequest,
        ctx: RequestContext,
    ) -> dict[str, Any]:
        if not self.is_it(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Only IT staff may link user accounts to the company Jira site and GitHub organization.",
                target_user_id=user_id,
            )

        user = identity_repo.get_user_by_id(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot link worktools for a deactivated account.",
            )

        effective_gh = payload.github_username.strip() or user.github_username
        res = self._run_org_worktool_provisioning(
            db,
            email=user.email,
            full_name=user.full_name,
            link_jira_site=payload.link_jira_site,
            link_github_org=payload.link_github_org,
            github_username=effective_gh,
        )
        if payload.link_jira_site:
            user.jira_site_linked = res["jira_linked"]
            if res["jira_account_id"]:
                user.jira_account_id = res["jira_account_id"]
        if payload.link_github_org:
            user.github_org_linked = res["github_linked"]
            if res["github_username"]:
                user.github_username = res["github_username"]

        identity_repo.add_audit_log(
            db,
            event_type="user.org_worktools_linked",
            status="success",
            detail=(
                f"IT linked org worktools for {user.email} "
                f"[Jira site: {res['jira_status']}, GitHub org: {res['github_status']}]"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=user.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={**res, "note": payload.note.strip()},
        )
        db.commit()
        refreshed = identity_repo.get_user_by_id(db, user.id)
        assert refreshed is not None
        return {
            "user": self.serialize_user(refreshed),
            "provisioning": res,
        }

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
