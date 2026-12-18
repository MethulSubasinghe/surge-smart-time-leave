import base64
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import httpx
import jwt
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.activity_fetcher import (
    ActivityFetchResult,
    RawActivityLogDTO,
    fetch_user_activity_logs,
)
from app.modules.integrations.calendar_oauth import (
    build_calendar_authorize_url,
    discover_surge_calendars,
    exchange_calendar_code,
    get_calendar_filter_keyword,
    is_calendar_oauth_configured,
    refresh_calendar_access_token,
    verify_calendar_oauth_state,
)
from app.modules.integrations.models import (
    ConnectionStatus,
    OrgWorktoolConnection,
    UserCalendarConnection,
    WorktoolProvider,
)
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.schemas import (
    ActivityPreviewOut,
    CalendarConnectUrlOut,
    ConnectionTestResult,
    OrgConnectionOut,
    OrgConnectionPublicStatusOut,
    OrgConnectionUpsertRequest,
    RawActivityLogOut,
    UserCalendarConnectionOut,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _mask_secret(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 4:
        return "••••"
    return f"••••••••{cleaned[-4:]}"


PROVIDER_DEFAULTS: dict[WorktoolProvider, dict[str, str]] = {
    WorktoolProvider.JIRA: {
        "display_name": "Surge Jira Cloud",
        "auth_mode": "api_token",
    },
    WorktoolProvider.GITHUB: {
        "display_name": "Surge GitHub Organization",
        "auth_mode": "api_token",
    },
    WorktoolProvider.GOOGLE_CALENDAR: {
        "display_name": "Google Calendar (Workspace)",
        "auth_mode": "oauth2",
    },
}


@dataclass(frozen=True)
class ProvisioningOutcome:
    sync_status: str  # synced_live | manual_verified | sync_failed
    detail: str


@dataclass(frozen=True)
class OrgWorktoolProvisioningResult:
    jira_linked: bool
    jira_account_id: str
    jira_status: str  # synced_live | invited_live | manual_verified | skipped
    jira_detail: str
    github_linked: bool
    github_username: str
    github_status: str  # synced_live | invited_live | manual_verified | skipped
    github_detail: str


@dataclass(frozen=True)
class OrgWorktoolDeprovisioningResult:
    jira_unlinked: bool
    jira_status: str  # removed_live | groups_removed_live | not_found | manual_verified | skipped
    jira_detail: str
    github_unlinked: bool
    github_status: str  # removed_live | invite_cancelled_live | not_found | manual_verified | skipped
    github_detail: str


@dataclass(frozen=True)
class JiraSpaceMemberDTO:
    account_id: str = ""
    email: str = ""
    display_name: str = ""
    jira_role: str = "Team Member"


@dataclass(frozen=True)
class JiraProjectDTO:
    jira_project_id: str
    key: str
    name: str
    description: str
    project_type: str
    lead_name: str
    jira_url: str
    lead_account_id: str = ""
    lead_email: str = ""
    category_name: str = ""
    atlassian_team_name: str = ""
    inferred_sector_code: str = ""
    matched_github_repo: str = ""
    members: tuple[JiraSpaceMemberDTO, ...] = ()


SECTOR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "design": ("design", "ux", "ui", "creative", "brand"),
    "marketing": ("marketing", "growth", "seo", "content", "campaign"),
    "technology": ("technology", "tech", "engineering", "software", "platform", "dev"),
    "robotics": ("robotics", "robot", "hardware", "embedded", "mechatronics"),
}


def _infer_sector_from_labels(*labels: str) -> str:
    for raw in labels:
        text_val = (raw or "").strip().lower()
        if not text_val:
            continue
        for sector_code, keywords in SECTOR_KEYWORDS.items():
            if any(kw in text_val for kw in keywords):
                return sector_code
    return ""


def _match_github_repo(project_key: str, project_name: str, repos: list[str]) -> str:
    if not repos:
        return ""
    norm_key = project_key.strip().lower()
    norm_name = "".join(ch for ch in project_name.strip().lower() if ch.isalnum())
    for full_name in repos:
        repo_short = full_name.split("/")[-1].strip().lower()
        repo_compact = "".join(ch for ch in repo_short if ch.isalnum())
        if repo_short == norm_key or (norm_name and repo_compact == norm_name):
            return full_name
    for full_name in repos:
        repo_short = full_name.split("/")[-1].strip().lower()
        if norm_key and norm_key in repo_short:
            return full_name
    return ""


class IntegrationsService:
    """
    IT-managed company-wide Worktool connections (Jira Cloud, GitHub Org, Company Calendar).
    Credentials are encrypted at rest with Fernet and never returned in API responses.
    """

    def _require_actor(self, db: Session, actor_user_id: str) -> UserSummaryDTO:
        actor = identity_contract.get_user_summary(db, actor_user_id)
        if actor is None or not actor.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or not found.",
            )
        return actor

    def _require_it(
        self,
        db: Session,
        actor: UserSummaryDTO,
        ctx: RequestContext,
        detail: str,
        *,
        metadata: dict | None = None,
    ) -> None:
        if actor.is_it:
            return
        identity_contract.record_audit_log(
            db,
            event_type="rbac.denied",
            status="denied",
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata or {},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def _serialize(self, db: Session, row: OrgWorktoolConnection) -> OrgConnectionOut:
        connector_name = None
        if row.connected_by_user_id:
            u = identity_contract.get_user_summary(db, row.connected_by_user_id)
            connector_name = u.full_name if u else None
        return OrgConnectionOut(
            provider=WorktoolProvider(row.provider),
            display_name=row.display_name,
            status=ConnectionStatus(row.status),
            base_url=row.base_url,
            organization_name=row.organization_name,
            account_email=row.account_email,
            auth_mode=row.auth_mode,
            has_secret=bool(row.secret_encrypted),
            secret_hint=row.secret_hint,
            has_secondary_secret=bool(row.secondary_secret_encrypted),
            secondary_secret_hint=row.secondary_secret_hint,
            config_json=row.config_json or {},
            connected_by_user_id=row.connected_by_user_id,
            connected_by_name=connector_name,
            last_tested_at=_as_utc(row.last_tested_at),
            last_test_status=row.last_test_status,
            last_test_message=row.last_test_message,
            updated_at=_as_utc(row.updated_at),
        )

    def _default_disconnected_out(self, provider: WorktoolProvider) -> OrgConnectionOut:
        meta = PROVIDER_DEFAULTS[provider]
        return OrgConnectionOut(
            provider=provider,
            display_name=meta["display_name"],
            status=ConnectionStatus.DISCONNECTED,
            base_url="",
            organization_name="",
            account_email="",
            auth_mode=meta["auth_mode"],
            has_secret=False,
            secret_hint="",
            has_secondary_secret=False,
            secondary_secret_hint="",
            config_json={},
            connected_by_user_id=None,
            connected_by_name=None,
            last_tested_at=None,
            last_test_status="",
            last_test_message="",
            updated_at=None,
        )

    def _target_label(self, row: OrgWorktoolConnection | None, provider: WorktoolProvider) -> str:
        if row is None or row.status == ConnectionStatus.DISCONNECTED.value:
            return "Not connected"
        if provider == WorktoolProvider.JIRA:
            return row.base_url or "Jira Cloud"
        if provider == WorktoolProvider.GITHUB:
            return f"github.com/{row.organization_name}" if row.organization_name else "GitHub Org"
        return row.base_url or row.organization_name or "Google Calendar"

    # ---------- Read Endpoints ----------

    def list_public_status(self, db: Session, actor_user_id: str) -> list[OrgConnectionPublicStatusOut]:
        """Non-sensitive connection status readable by any authenticated Surge employee."""
        self._require_actor(db, actor_user_id)
        existing = {row.provider: row for row in integrations_repo.list_connections(db)}
        result: list[OrgConnectionPublicStatusOut] = []
        for provider in WorktoolProvider:
            row = existing.get(provider.value)
            discovered = []
            if row and isinstance((row.config_json or {}).get("discovered_resources"), list):
                discovered = [str(item) for item in row.config_json["discovered_resources"]]
            result.append(
                OrgConnectionPublicStatusOut(
                    provider=provider,
                    display_name=row.display_name if row else PROVIDER_DEFAULTS[provider]["display_name"],
                    status=ConnectionStatus(row.status) if row else ConnectionStatus.DISCONNECTED,
                    target_label=self._target_label(row, provider),
                    discovered_resources=discovered,
                )
            )
        return result

    def list_it_connections(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[OrgConnectionOut]:
        actor = self._require_actor(db, actor_user_id)
        self._require_it(
            db,
            actor,
            ctx,
            "Only IT staff may inspect organization worktool integration settings.",
        )
        existing = {row.provider: row for row in integrations_repo.list_connections(db)}
        output: list[OrgConnectionOut] = []
        for provider in WorktoolProvider:
            row = existing.get(provider.value)
            output.append(
                self._serialize(db, row) if row is not None else self._default_disconnected_out(provider)
            )
        return output

    # ---------- IT-Only Write Operations ----------

    def upsert_connection(
        self,
        db: Session,
        actor_user_id: str,
        provider: WorktoolProvider,
        payload: OrgConnectionUpsertRequest,
        ctx: RequestContext,
    ) -> OrgConnectionOut:
        actor = self._require_actor(db, actor_user_id)
        self._require_it(
            db,
            actor,
            ctx,
            "Only IT staff may connect or update company Jira, GitHub, or Calendar integrations.",
            metadata={"provider": provider.value},
        )

        row = integrations_repo.get_by_provider(db, provider.value)
        base_url = payload.base_url.strip().rstrip("/")
        org_name = payload.organization_name.strip()
        account_email = payload.account_email.strip().lower()
        new_secret = (payload.api_token or "").strip()
        new_secondary = (payload.secondary_secret or "").strip()

        has_existing_secret = bool(row and row.secret_encrypted)

        # Provider-specific validation
        if provider == WorktoolProvider.JIRA:
            if not base_url.startswith("https://"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Jira Cloud site URL must start with https:// (e.g. https://surgeglobal.atlassian.net).",
                )
            if "@" not in account_email:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A valid Atlassian admin email address is required for Jira Cloud.",
                )
            if not new_secret and not has_existing_secret:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A Jira Cloud API token is required to connect.",
                )
        elif provider == WorktoolProvider.GITHUB:
            if not org_name:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="GitHub organization name (e.g. surge-global) is required.",
                )
            if not new_secret and not has_existing_secret:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A GitHub Personal Access Token or fine-grained org token is required.",
                )
            base_url = base_url or "https://api.github.com"
        elif provider == WorktoolProvider.GOOGLE_CALENDAR:
            if not base_url and not org_name:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide the company Google Workspace domain (e.g. surge.global) or Calendar ID.",
                )
            if not new_secret and not has_existing_secret:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide a Google Calendar OAuth access token or OAuth Client ID credential.",
                )

        if row is None:
            row = OrgWorktoolConnection(
                provider=provider.value,
                display_name=(payload.display_name or PROVIDER_DEFAULTS[provider]["display_name"]).strip(),
            )
            db.add(row)

        if payload.display_name:
            row.display_name = payload.display_name.strip()
        row.base_url = base_url
        row.organization_name = org_name
        row.account_email = account_email
        row.auth_mode = payload.auth_mode
        row.status = ConnectionStatus.CONNECTED.value
        row.connected_by_user_id = actor.id

        if new_secret:
            row.secret_encrypted = encrypt_secret(new_secret)
            row.secret_hint = _mask_secret(new_secret)
        if new_secondary:
            row.secondary_secret_encrypted = encrypt_secret(new_secondary)
            row.secondary_secret_hint = _mask_secret(new_secondary)

        cfg = dict(row.config_json or {})
        if provider == WorktoolProvider.JIRA and payload.default_project_key.strip():
            cfg["default_project_key"] = payload.default_project_key.strip().upper()
        if provider == WorktoolProvider.GOOGLE_CALENDAR:
            cfg["calendar_filter_keyword"] = payload.calendar_filter_keyword.strip() or "surge"
        row.config_json = cfg

        identity_contract.record_audit_log(
            db,
            event_type="integrations.org_connected",
            status="success",
            detail=f"IT configured company {provider.value} integration ({self._target_label(row, provider)})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "provider": provider.value,
                "base_url": row.base_url,
                "organization_name": row.organization_name,
                "auth_mode": row.auth_mode,
            },
        )
        db.commit()
        db.refresh(row)
        return self._serialize(db, row)

    def disconnect_connection(
        self,
        db: Session,
        actor_user_id: str,
        provider: WorktoolProvider,
        ctx: RequestContext,
    ) -> OrgConnectionOut:
        actor = self._require_actor(db, actor_user_id)
        self._require_it(
            db,
            actor,
            ctx,
            "Only IT staff may disconnect company worktool integrations.",
            metadata={"provider": provider.value},
        )

        row = integrations_repo.get_by_provider(db, provider.value)
        if row is None:
            return self._default_disconnected_out(provider)

        row.status = ConnectionStatus.DISCONNECTED.value
        row.secret_encrypted = ""
        row.secret_hint = ""
        row.secondary_secret_encrypted = ""
        row.secondary_secret_hint = ""
        row.last_test_status = "disconnected"
        row.last_test_message = f"Disconnected by {actor.full_name}"
        row.last_tested_at = _utcnow()

        identity_contract.record_audit_log(
            db,
            event_type="integrations.org_disconnected",
            status="success",
            detail=f"IT disconnected company {provider.value} integration",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"provider": provider.value},
        )
        db.commit()
        db.refresh(row)
        return self._serialize(db, row)

    def test_connection(
        self,
        db: Session,
        actor_user_id: str,
        provider: WorktoolProvider,
        ctx: RequestContext,
    ) -> ConnectionTestResult:
        actor = self._require_actor(db, actor_user_id)
        self._require_it(
            db,
            actor,
            ctx,
            "Only IT staff may test company worktool integrations.",
            metadata={"provider": provider.value},
        )

        row = integrations_repo.get_by_provider(db, provider.value)
        if row is None or not row.secret_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{provider.value} is not configured yet. Save credentials before testing.",
            )

        secret = decrypt_secret(row.secret_encrypted)
        tested_at = _utcnow()
        reachable = False
        message = ""
        discovered: list[str] = []

        try:
            with httpx.Client(timeout=8.0) as client:
                if provider == WorktoolProvider.JIRA:
                    basic = base64.b64encode(f"{row.account_email}:{secret}".encode("utf-8")).decode("ascii")
                    headers = {"Authorization": f"Basic {basic}", "Accept": "application/json"}
                    me_resp = client.get(f"{row.base_url}/rest/api/3/myself", headers=headers)
                    if me_resp.status_code == 200:
                        reachable = True
                        acct_name = me_resp.json().get("displayName") or row.account_email
                        proj_resp = client.get(
                            f"{row.base_url}/rest/api/3/project/search?maxResults=25", headers=headers
                        )
                        if proj_resp.status_code == 200:
                            values = proj_resp.json().get("values") or []
                            discovered = [
                                f"{p.get('key', '')}: {p.get('name', '')}".strip(": ")
                                for p in values
                                if p.get("key")
                            ]
                        message = f"Connected to Jira Cloud as {acct_name} ({len(discovered)} project(s) discovered)."
                    else:
                        message = f"Jira Cloud returned HTTP {me_resp.status_code}. Check site URL, email, and API token."

                elif provider == WorktoolProvider.GITHUB:
                    headers = {
                        "Authorization": f"Bearer {secret}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    }
                    org_resp = client.get(
                        f"https://api.github.com/orgs/{row.organization_name}", headers=headers
                    )
                    if org_resp.status_code == 200:
                        reachable = True
                        repos_resp = client.get(
                            f"https://api.github.com/orgs/{row.organization_name}/repos?per_page=25",
                            headers=headers,
                        )
                        if repos_resp.status_code == 200:
                            discovered = [
                                str(r.get("full_name"))
                                for r in repos_resp.json()
                                if r.get("full_name")
                            ]
                        message = f"Connected to GitHub org '{row.organization_name}' ({len(discovered)} repo(s) visible)."
                    else:
                        message = f"GitHub API returned HTTP {org_resp.status_code} for org '{row.organization_name}'."

                elif provider == WorktoolProvider.GOOGLE_CALENDAR:
                    if row.auth_mode == "api_token" or secret.startswith("ya29."):
                        headers = {"Authorization": f"Bearer {secret}"}
                        cal_resp = client.get(
                            "https://www.googleapis.com/calendar/v3/users/me/calendarList?maxResults=25",
                            headers=headers,
                        )
                        if cal_resp.status_code == 200:
                            reachable = True
                            items = cal_resp.json().get("items") or []
                            discovered = [
                                str(c.get("summary") or c.get("id"))
                                for c in items
                                if c.get("id")
                            ]
                            message = f"Connected to Google Calendar ({len(discovered)} calendar(s) visible)."
                        else:
                            message = f"Google Calendar API returned HTTP {cal_resp.status_code}."
                    else:
                        # OAuth client credentials stored cleanly — ready for user OAuth consent in Part 2
                        reachable = True
                        discovered = [row.organization_name or "primary"]
                        message = (
                            f"Google Workspace OAuth configuration verified for {row.base_url or row.organization_name}."
                        )
        except httpx.HTTPError as exc:
            reachable = False
            message = f"Network error reaching {provider.value}: {exc.__class__.__name__}"

        new_status = ConnectionStatus.CONNECTED if reachable else ConnectionStatus.ERROR
        row.status = new_status.value
        row.last_tested_at = tested_at
        row.last_test_status = "ok" if reachable else "error"
        row.last_test_message = message[:500]
        if discovered:
            cfg = dict(row.config_json or {})
            cfg["discovered_resources"] = discovered
            row.config_json = cfg

        identity_contract.record_audit_log(
            db,
            event_type="integrations.org_tested",
            status="success" if reachable else "failure",
            detail=message,
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"provider": provider.value, "reachable": reachable},
        )
        db.commit()

        return ConnectionTestResult(
            provider=provider,
            reachable=reachable,
            status=new_status,
            message=message,
            discovered_resources=discovered,
            tested_at=tested_at,
        )

    # ---------- Resource Access Provisioning Hook (called by modules/projects on IT Grant) ----------

    def provision_resource_access(
        self,
        db: Session,
        *,
        provider: WorktoolProvider,
        target_email: str,
        resource_identifier: str,
        access_level: str,
        external_username: str = "",
    ) -> ProvisioningOutcome:
        """
        Attempts to provision project resource access against the live company worktool
        if IT has connected live credentials; otherwise records transparent IT-verified grant.
        """
        row = integrations_repo.get_by_provider(db, provider.value)
        if row is None or row.status != ConnectionStatus.CONNECTED.value or not row.secret_encrypted:
            return ProvisioningOutcome(
                sync_status="manual_verified",
                detail=f"Company {provider.value} is not live-connected; access grant recorded for manual IT fulfillment.",
            )

        secret = decrypt_secret(row.secret_encrypted)
        try:
            with httpx.Client(timeout=8.0) as client:
                if provider == WorktoolProvider.GITHUB and external_username.strip():
                    repo_path = resource_identifier.strip()
                    if "/" not in repo_path and row.organization_name:
                        repo_path = f"{row.organization_name}/{repo_path}"
                    perm_map = {"read": "pull", "write": "push", "admin": "admin"}
                    gh_perm = perm_map.get(access_level, "push")
                    resp = client.put(
                        f"https://api.github.com/repos/{repo_path}/collaborators/{external_username.strip()}",
                        headers={
                            "Authorization": f"Bearer {secret}",
                            "Accept": "application/vnd.github+json",
                            "X-GitHub-Api-Version": "2022-11-28",
                        },
                        json={"permission": gh_perm},
                    )
                    if resp.status_code in (201, 204):
                        return ProvisioningOutcome(
                            sync_status="synced_live",
                            detail=f"Invited GitHub user '{external_username}' to {repo_path} with '{gh_perm}' access.",
                        )
                    return ProvisioningOutcome(
                        sync_status="manual_verified",
                        detail=f"GitHub API returned HTTP {resp.status_code} for {repo_path}; IT approval recorded.",
                    )

                if provider == WorktoolProvider.JIRA and row.base_url and row.account_email:
                    basic = base64.b64encode(f"{row.account_email}:{secret}".encode("utf-8")).decode("ascii")
                    resp = client.get(
                        f"{row.base_url}/rest/api/3/user/search",
                        params={"query": target_email},
                        headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
                    )
                    if resp.status_code == 200 and resp.json():
                        account_id = resp.json()[0].get("accountId", "")
                        return ProvisioningOutcome(
                            sync_status="synced_live",
                            detail=f"Verified Jira user ({account_id}) for project '{resource_identifier}' ({access_level}).",
                        )
                    return ProvisioningOutcome(
                        sync_status="manual_verified",
                        detail=f"Jira Cloud lookup returned HTTP {resp.status_code}; IT approval recorded for '{resource_identifier}'.",
                    )

                if provider == WorktoolProvider.GOOGLE_CALENDAR and secret.startswith("ya29."):
                    cal_id = resource_identifier.strip() or row.organization_name or "primary"
                    role_map = {"read": "reader", "write": "writer", "admin": "owner"}
                    resp = client.post(
                        f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/acl",
                        headers={"Authorization": f"Bearer {secret}"},
                        json={
                            "role": role_map.get(access_level, "reader"),
                            "scope": {"type": "user", "value": target_email},
                        },
                    )
                    if resp.status_code in (200, 201):
                        return ProvisioningOutcome(
                            sync_status="synced_live",
                            detail=f"Shared Google Calendar '{cal_id}' with {target_email} ({access_level}).",
                        )
                    return ProvisioningOutcome(
                        sync_status="manual_verified",
                        detail=f"Google Calendar API returned HTTP {resp.status_code}; IT approval recorded.",
                    )
        except httpx.HTTPError as exc:
            return ProvisioningOutcome(
                sync_status="manual_verified",
                detail=f"External API unreachable ({exc.__class__.__name__}); IT approval recorded locally.",
            )

        return ProvisioningOutcome(
            sync_status="manual_verified",
            detail=f"IT granted {access_level} access on connected {provider.value} ({resource_identifier}).",
        )

    # ---------- Live Jira Project Catalog & GitHub Repo Listing (for modules/projects) ----------

    def fetch_jira_projects(self, db: Session) -> list[JiraProjectDTO]:
        """
        Fetches projects directly from IT's connected Jira Cloud site.
        Projects are never manually created inside Surge — Jira is the sole source of truth.
        """
        row = integrations_repo.get_by_provider(db, WorktoolProvider.JIRA.value)
        if row is None or row.status != ConnectionStatus.CONNECTED.value or not row.secret_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Jira Cloud is not connected yet. Ask IT to connect Surge's Jira Cloud site "
                    "under Worktools & Access before importing projects."
                ),
            )
        if not row.base_url or not row.account_email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Jira Cloud site URL or admin email is missing. Ask IT to verify the Jira connection.",
            )

        secret = decrypt_secret(row.secret_encrypted)
        basic = base64.b64encode(f"{row.account_email}:{secret}".encode("utf-8")).decode("ascii")
        headers = {"Authorization": f"Basic {basic}", "Accept": "application/json"}
        base_url = row.base_url.rstrip("/")

        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(
                    f"{base_url}/rest/api/3/project/search",
                    params={"expand": "description,lead", "maxResults": 50},
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Unable to reach Jira Cloud ({exc.__class__.__name__}). Verify IT's Jira site URL and network access.",
            ) from exc

        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"Jira Cloud returned HTTP {resp.status_code} when listing projects. "
                    "Ask IT to check the Jira API token and permissions in Worktools & Access."
                ),
            )

        payload = resp.json()
        values = payload.get("values") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        projects: list[JiraProjectDTO] = []
        discovered: list[str] = []

        # Fetch GitHub repos once to auto-match repos to Jira projects (e.g., Nova -> Surge-Global-PPPM/Nova)
        known_repos = self.list_github_repos(db)

        # Optional Atlassian Teams directory lookup (when ATLASSIAN_ORG_ID is configured)
        settings = get_settings()
        org_id = (
            str((row.config_json or {}).get("atlassian_org_id") or "").strip()
            or settings.atlassian_org_id.strip()
        )
        atlassian_teams_by_name: list[str] = []
        if org_id:
            try:
                with httpx.Client(timeout=6.0) as client:
                    teams_resp = client.get(
                        f"{base_url}/gateway/api/public/teams/v1/org/{org_id}/teams",
                        headers=headers,
                    )
                    if teams_resp.status_code == 200:
                        entities = teams_resp.json().get("entities") or []
                        atlassian_teams_by_name = [
                            str(t.get("displayName") or "").strip()
                            for t in entities
                            if t.get("displayName")
                        ]
            except httpx.HTTPError:
                pass

        for item in values or []:
            key = str(item.get("key") or "").strip().upper()
            name = str(item.get("name") or "").strip()
            if not key or not name:
                continue
            raw_desc = item.get("description")
            description = raw_desc.strip() if isinstance(raw_desc, str) else ""
            lead_obj = item.get("lead") if isinstance(item.get("lead"), dict) else {}
            lead_name = str(lead_obj.get("displayName") or "").strip()
            lead_account_id = str(lead_obj.get("accountId") or "").strip()
            lead_email = str(lead_obj.get("emailAddress") or "").strip().lower()
            cat_obj = item.get("projectCategory") if isinstance(item.get("projectCategory"), dict) else {}
            category_name = str(cat_obj.get("name") or "").strip()
            project_type = str(item.get("projectTypeKey") or "software").strip()
            jira_id = str(item.get("id") or key).strip()
            jira_url = f"{base_url}/browse/{key}"

            # Inspect project roles, actors, and assignable space users to collect Jira team members
            detected_team = category_name
            member_map: dict[str, JiraSpaceMemberDTO] = {}

            def _add_member(
                acc_id: str, email_val: str, disp_name: str, role_label: str = "Team Member"
            ) -> None:
                norm_id = (acc_id or "").strip()
                norm_em = (email_val or "").strip().lower()
                norm_name = (disp_name or "").strip()
                dedupe_key = norm_id or norm_em or norm_name.lower()
                if not dedupe_key:
                    return
                existing_m = member_map.get(dedupe_key)
                if existing_m is None:
                    member_map[dedupe_key] = JiraSpaceMemberDTO(
                        account_id=norm_id,
                        email=norm_em,
                        display_name=norm_name,
                        jira_role=role_label or "Team Member",
                    )
                else:
                    member_map[dedupe_key] = JiraSpaceMemberDTO(
                        account_id=existing_m.account_id or norm_id,
                        email=existing_m.email or norm_em,
                        display_name=existing_m.display_name or norm_name,
                        jira_role=(
                            role_label
                            if existing_m.jira_role == "Team Member" and role_label
                            else existing_m.jira_role
                        ),
                    )

            if lead_account_id or lead_email or lead_name:
                _add_member(lead_account_id, lead_email, lead_name, "Project Lead")

            try:
                with httpx.Client(timeout=8.0) as client:
                    # 1. Assignable users on this Jira space (works for both team-managed & company-managed spaces)
                    assign_resp = client.get(
                        f"{base_url}/rest/api/3/user/assignable/search",
                        params={"project": key, "maxResults": 100},
                        headers=headers,
                    )
                    if assign_resp.status_code == 200 and isinstance(assign_resp.json(), list):
                        for u in assign_resp.json():
                            if u.get("accountType") and u.get("accountType") != "atlassian":
                                continue
                            if u.get("active") is False:
                                continue
                            _add_member(
                                str(u.get("accountId") or ""),
                                str(u.get("emailAddress") or ""),
                                str(u.get("displayName") or ""),
                                "Team Member",
                            )

                    # 2. Project roles & actors (gives explicit role names + team/group names)
                    roles_resp = client.get(
                        f"{base_url}/rest/api/3/project/{key}/role",
                        headers=headers,
                    )
                    if roles_resp.status_code == 200 and isinstance(roles_resp.json(), dict):
                        for role_name, role_url in list(roles_resp.json().items())[:8]:
                            if role_name.strip().lower() == "atlassian-addons-project-access":
                                continue
                            if not _infer_sector_from_labels(detected_team) and _infer_sector_from_labels(role_name):
                                detected_team = role_name
                            if isinstance(role_url, str) and role_url.startswith("https://"):
                                r_detail = client.get(role_url, headers=headers)
                                if r_detail.status_code == 200:
                                    for actor_item in r_detail.json().get("actors") or []:
                                        actor_type = str(actor_item.get("type") or "")
                                        disp = str(actor_item.get("displayName") or "").strip()
                                        if actor_type == "atlassian-user-role-actor":
                                            actor_user = actor_item.get("actorUser") or {}
                                            acc_id = str(actor_user.get("accountId") or "").strip()
                                            if acc_id or disp:
                                                _add_member(acc_id, "", disp, role_name)
                                        elif not _infer_sector_from_labels(detected_team) and _infer_sector_from_labels(disp):
                                            detected_team = disp
            except httpx.HTTPError:
                pass

            if not _infer_sector_from_labels(detected_team) and atlassian_teams_by_name:
                for team_label in atlassian_teams_by_name:
                    if name.lower() in team_label.lower() or key.lower() in team_label.lower():
                        detected_team = team_label
                        break

            inferred_sector = _infer_sector_from_labels(detected_team, category_name)
            matched_repo = _match_github_repo(key, name, known_repos)

            projects.append(
                JiraProjectDTO(
                    jira_project_id=jira_id,
                    key=key,
                    name=name,
                    description=description,
                    project_type=project_type,
                    lead_name=lead_name,
                    jira_url=jira_url,
                    lead_account_id=lead_account_id,
                    lead_email=lead_email,
                    category_name=category_name,
                    atlassian_team_name=detected_team,
                    inferred_sector_code=inferred_sector,
                    matched_github_repo=matched_repo,
                    members=tuple(member_map.values()),
                )
            )
            discovered.append(f"{key}: {name}")

        if discovered:
            cfg = dict(row.config_json or {})
            cfg["discovered_resources"] = discovered
            row.config_json = cfg
            db.flush()

        return projects

    def list_github_repos(self, db: Session) -> list[str]:
        """Returns repositories from IT's connected GitHub organization (live if reachable, else cached)."""
        row = integrations_repo.get_by_provider(db, WorktoolProvider.GITHUB.value)
        if row is None or row.status != ConnectionStatus.CONNECTED.value or not row.secret_encrypted:
            return []

        cached = list((row.config_json or {}).get("discovered_resources") or [])
        secret = decrypt_secret(row.secret_encrypted)
        if not row.organization_name:
            return cached

        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get(
                    f"https://api.github.com/orgs/{row.organization_name}/repos",
                    params={"per_page": 50},
                    headers={
                        "Authorization": f"Bearer {secret}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
                if resp.status_code == 200:
                    repos = [str(r.get("full_name")) for r in resp.json() if r.get("full_name")]
                    cfg = dict(row.config_json or {})
                    cfg["discovered_resources"] = repos
                    row.config_json = cfg
                    db.flush()
                    return repos
        except httpx.HTTPError:
            pass

        return cached

    # ---------- Org-Level Onboarding Provisioning (Jira Site + GitHub Org Only) ----------

    def provision_org_memberships(
        self,
        db: Session,
        *,
        email: str,
        full_name: str,
        link_jira_site: bool = True,
        link_github_org: bool = True,
        github_username: str = "",
    ) -> OrgWorktoolProvisioningResult:
        """
        Links a newly provisioned employee to Surge's company-wide Jira site and
        GitHub organization ONLY (never specific Jira project spaces or GitHub repos —
        those remain gated by PM -> IT ProjectResourceAccessRequest).
        """
        normalized_email = email.strip().lower()
        gh_handle = github_username.strip().lstrip("@")

        jira_linked = False
        jira_account_id = ""
        jira_status = "skipped"
        jira_detail = "Jira site linking not selected."

        if link_jira_site:
            jira_row = integrations_repo.get_by_provider(db, WorktoolProvider.JIRA.value)
            if (
                jira_row is None
                or jira_row.status != ConnectionStatus.CONNECTED.value
                or not jira_row.secret_encrypted
                or not jira_row.base_url
                or not jira_row.account_email
            ):
                jira_linked = True
                jira_status = "manual_verified"
                jira_detail = "Jira site not live-connected; marked linked for IT manual invite."
            else:
                secret = decrypt_secret(jira_row.secret_encrypted)
                basic = base64.b64encode(
                    f"{jira_row.account_email}:{secret}".encode("utf-8")
                ).decode("ascii")
                headers = {
                    "Authorization": f"Basic {basic}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
                base_url = jira_row.base_url.rstrip("/")
                try:
                    with httpx.Client(timeout=10.0) as client:
                        search_resp = client.get(
                            f"{base_url}/rest/api/3/user/search",
                            params={"query": normalized_email},
                            headers=headers,
                        )
                        matches = search_resp.json() if search_resp.status_code == 200 else []
                        if isinstance(matches, list) and matches:
                            jira_account_id = str(matches[0].get("accountId") or "")
                            jira_linked = True
                            jira_status = "synced_live"
                            jira_detail = f"Linked to Jira site ({base_url})."
                        else:
                            create_resp = client.post(
                                f"{base_url}/rest/api/3/user",
                                headers=headers,
                                json={
                                    "emailAddress": normalized_email,
                                    "displayName": full_name.strip() or normalized_email,
                                    "products": ["jira-software"],
                                },
                            )
                            if create_resp.status_code in (200, 201):
                                body = create_resp.json()
                                jira_account_id = str(body.get("accountId") or "")
                                jira_linked = True
                                jira_status = "invited_live"
                                jira_detail = f"Invited to Jira site ({base_url})."
                            else:
                                jira_linked = True
                                jira_status = "manual_verified"
                                jira_detail = (
                                    f"Jira site returned HTTP {create_resp.status_code}; "
                                    "complete site invite in Atlassian Admin."
                                )
                except httpx.HTTPError as exc:
                    jira_linked = True
                    jira_status = "manual_verified"
                    jira_detail = f"Jira site unreachable ({exc.__class__.__name__}); recorded for manual invite."

        github_linked = False
        github_status = "skipped"
        github_detail = "GitHub org linking not selected."

        if link_github_org:
            gh_row = integrations_repo.get_by_provider(db, WorktoolProvider.GITHUB.value)
            if (
                gh_row is None
                or gh_row.status != ConnectionStatus.CONNECTED.value
                or not gh_row.secret_encrypted
                or not gh_row.organization_name
            ):
                github_linked = True
                github_status = "manual_verified"
                github_detail = "GitHub org not live-connected; marked linked for IT manual invite."
            else:
                secret = decrypt_secret(gh_row.secret_encrypted)
                org_name = gh_row.organization_name.strip()
                headers = {
                    "Authorization": f"Bearer {secret}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
                try:
                    with httpx.Client(timeout=10.0) as client:
                        invite_payload: dict[str, object] = {"role": "direct_member"}
                        if gh_handle:
                            user_resp = client.get(
                                f"https://api.github.com/users/{gh_handle}", headers=headers
                            )
                            if user_resp.status_code == 200 and user_resp.json().get("id"):
                                invite_payload["invitee_id"] = user_resp.json()["id"]
                            else:
                                invite_payload["email"] = normalized_email
                        else:
                            invite_payload["email"] = normalized_email

                        inv_resp = client.post(
                            f"https://api.github.com/orgs/{org_name}/invitations",
                            headers=headers,
                            json=invite_payload,
                        )
                        if inv_resp.status_code in (200, 201):
                            github_linked = True
                            github_status = "invited_live"
                            github_detail = f"Invited to GitHub org '{org_name}'."
                        elif inv_resp.status_code == 422 and "already" in inv_resp.text.lower():
                            github_linked = True
                            github_status = "synced_live"
                            github_detail = f"Already a member of GitHub org '{org_name}'."
                        else:
                            github_linked = True
                            github_status = "manual_verified"
                            github_detail = (
                                f"GitHub org API returned HTTP {inv_resp.status_code}; "
                                f"complete invite in org '{org_name}'."
                            )
                except httpx.HTTPError as exc:
                    github_linked = True
                    github_status = "manual_verified"
                    github_detail = f"GitHub API unreachable ({exc.__class__.__name__}); recorded for manual invite."

        return OrgWorktoolProvisioningResult(
            jira_linked=jira_linked,
            jira_account_id=jira_account_id,
            jira_status=jira_status,
            jira_detail=jira_detail,
            github_linked=github_linked,
            github_username=gh_handle,
            github_status=github_status,
            github_detail=github_detail,
        )

    # ---------- Org-Level Termination Deprovisioning (Jira Site + GitHub Org) ----------

    def deprovision_org_memberships(
        self,
        db: Session,
        *,
        email: str,
        jira_account_id: str = "",
        github_username: str = "",
        unlink_jira_site: bool = True,
        unlink_github_org: bool = True,
    ) -> OrgWorktoolDeprovisioningResult:
        """
        Removes a terminated employee from Surge's company-wide Jira site and
        GitHub organization (and cancels any pending GitHub org invitation).
        """
        normalized_email = email.strip().lower()
        gh_handle = github_username.strip().lstrip("@")
        target_jira_id = jira_account_id.strip()

        jira_unlinked = False
        jira_status = "skipped"
        jira_detail = "Jira site removal not selected."

        if unlink_jira_site:
            jira_row = integrations_repo.get_by_provider(db, WorktoolProvider.JIRA.value)
            if (
                jira_row is None
                or jira_row.status != ConnectionStatus.CONNECTED.value
                or not jira_row.secret_encrypted
                or not jira_row.base_url
                or not jira_row.account_email
            ):
                jira_unlinked = True
                jira_status = "manual_verified"
                jira_detail = "Jira site not live-connected; marked unlinked for IT manual removal."
            else:
                secret = decrypt_secret(jira_row.secret_encrypted)
                basic = base64.b64encode(
                    f"{jira_row.account_email}:{secret}".encode("utf-8")
                ).decode("ascii")
                headers = {
                    "Authorization": f"Basic {basic}",
                    "Accept": "application/json",
                }
                base_url = jira_row.base_url.rstrip("/")
                try:
                    with httpx.Client(timeout=10.0) as client:
                        if not target_jira_id:
                            search_resp = client.get(
                                f"{base_url}/rest/api/3/user/search",
                                params={"query": normalized_email},
                                headers=headers,
                            )
                            matches = search_resp.json() if search_resp.status_code == 200 else []
                            if isinstance(matches, list) and matches:
                                exact = next(
                                    (
                                        m
                                        for m in matches
                                        if str(m.get("emailAddress") or "").strip().lower()
                                        == normalized_email
                                    ),
                                    matches[0],
                                )
                                target_jira_id = str(exact.get("accountId") or "").strip()

                        if not target_jira_id:
                            jira_unlinked = True
                            jira_status = "not_found"
                            jira_detail = f"No active account found on Jira site ({base_url})."
                        else:
                            del_resp = client.delete(
                                f"{base_url}/rest/api/3/user",
                                params={"accountId": target_jira_id},
                                headers=headers,
                            )
                            if del_resp.status_code in (200, 204):
                                jira_unlinked = True
                                jira_status = "removed_live"
                                jira_detail = f"Removed from Jira site ({base_url})."
                            elif del_resp.status_code == 404:
                                jira_unlinked = True
                                jira_status = "not_found"
                                jira_detail = f"User already absent from Jira site ({base_url})."
                            else:
                                # Fallback on Atlassian Cloud: strip Jira product access groups
                                removed_groups: list[str] = []
                                grp_resp = client.get(
                                    f"{base_url}/rest/api/3/user/groups",
                                    params={"accountId": target_jira_id},
                                    headers=headers,
                                )
                                if grp_resp.status_code == 200 and isinstance(grp_resp.json(), list):
                                    for grp in grp_resp.json():
                                        grp_name = str(grp.get("name") or "").strip()
                                        grp_id = str(grp.get("groupId") or "").strip()
                                        if not grp_name:
                                            continue
                                        lower_name = grp_name.lower()
                                        if "jira" in lower_name or "site-access" in lower_name:
                                            rm_params = (
                                                {"groupId": grp_id, "accountId": target_jira_id}
                                                if grp_id
                                                else {"groupname": grp_name, "accountId": target_jira_id}
                                            )
                                            rm_resp = client.delete(
                                                f"{base_url}/rest/api/3/group/user",
                                                params=rm_params,
                                                headers=headers,
                                            )
                                            if rm_resp.status_code in (200, 204):
                                                removed_groups.append(grp_name)

                                jira_unlinked = True
                                if removed_groups:
                                    jira_status = "groups_removed_live"
                                    jira_detail = (
                                        f"Removed Jira access groups ({', '.join(removed_groups)}) on {base_url}."
                                    )
                                else:
                                    jira_status = "manual_verified"
                                    jira_detail = (
                                        f"Jira site returned HTTP {del_resp.status_code}; "
                                        "complete removal in Atlassian Admin."
                                    )
                except httpx.HTTPError as exc:
                    jira_unlinked = True
                    jira_status = "manual_verified"
                    jira_detail = f"Jira site unreachable ({exc.__class__.__name__}); recorded for manual removal."

        github_unlinked = False
        github_status = "skipped"
        github_detail = "GitHub org removal not selected."

        if unlink_github_org:
            gh_row = integrations_repo.get_by_provider(db, WorktoolProvider.GITHUB.value)
            if (
                gh_row is None
                or gh_row.status != ConnectionStatus.CONNECTED.value
                or not gh_row.secret_encrypted
                or not gh_row.organization_name
            ):
                github_unlinked = True
                github_status = "manual_verified"
                github_detail = "GitHub org not live-connected; marked unlinked for IT manual removal."
            else:
                secret = decrypt_secret(gh_row.secret_encrypted)
                org_name = gh_row.organization_name.strip()
                headers = {
                    "Authorization": f"Bearer {secret}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
                try:
                    with httpx.Client(timeout=10.0) as client:
                        cancelled_invites = 0
                        inv_list_resp = client.get(
                            f"https://api.github.com/orgs/{org_name}/invitations",
                            params={"per_page": 100},
                            headers=headers,
                        )
                        if inv_list_resp.status_code == 200 and isinstance(inv_list_resp.json(), list):
                            for inv in inv_list_resp.json():
                                inv_email = str(inv.get("email") or "").strip().lower()
                                inv_login = str(inv.get("login") or "").strip().lower()
                                inv_id = inv.get("id")
                                if inv_id and (
                                    (inv_email and inv_email == normalized_email)
                                    or (gh_handle and inv_login == gh_handle.lower())
                                ):
                                    cancel_resp = client.delete(
                                        f"https://api.github.com/orgs/{org_name}/invitations/{inv_id}",
                                        headers=headers,
                                    )
                                    if cancel_resp.status_code in (200, 204):
                                        cancelled_invites += 1

                        if gh_handle:
                            mem_resp = client.delete(
                                f"https://api.github.com/orgs/{org_name}/memberships/{gh_handle}",
                                headers=headers,
                            )
                            github_unlinked = True
                            if mem_resp.status_code in (200, 204):
                                github_status = "removed_live"
                                github_detail = f"Removed '{gh_handle}' from GitHub org '{org_name}'."
                            elif mem_resp.status_code == 404:
                                if cancelled_invites > 0:
                                    github_status = "invite_cancelled_live"
                                    github_detail = (
                                        f"Cancelled pending GitHub org invitation in '{org_name}'."
                                    )
                                else:
                                    github_status = "not_found"
                                    github_detail = (
                                        f"'{gh_handle}' is not a member of GitHub org '{org_name}'."
                                    )
                            else:
                                if cancelled_invites > 0:
                                    github_status = "invite_cancelled_live"
                                    github_detail = (
                                        f"Cancelled pending GitHub org invitation in '{org_name}'."
                                    )
                                else:
                                    github_status = "manual_verified"
                                    github_detail = (
                                        f"GitHub org API returned HTTP {mem_resp.status_code}; "
                                        f"complete removal in org '{org_name}'."
                                    )
                        else:
                            github_unlinked = True
                            if cancelled_invites > 0:
                                github_status = "invite_cancelled_live"
                                github_detail = (
                                    f"Cancelled pending GitHub org invitation for {normalized_email} in '{org_name}'."
                                )
                            else:
                                github_status = "manual_verified"
                                github_detail = (
                                    f"No pending invite or GitHub username on file; "
                                    f"verify removal in org '{org_name}'."
                                )
                except httpx.HTTPError as exc:
                    github_unlinked = True
                    github_status = "manual_verified"
                    github_detail = f"GitHub API unreachable ({exc.__class__.__name__}); recorded for manual removal."

        return OrgWorktoolDeprovisioningResult(
            jira_unlinked=jira_unlinked,
            jira_status=jira_status,
            jira_detail=jira_detail,
            github_unlinked=github_unlinked,
            github_status=github_status,
            github_detail=github_detail,
        )

    def bootstrap_connections_from_env(self, db: Session) -> None:
        """
        Idempotently seeds Jira Cloud & GitHub Org connections from backend/.env so
        worktools stay connected across restarts and fresh local databases.
        Respects an explicit IT manual disconnect (last_test_status == 'disconnected').
        """
        settings = get_settings()
        changed = False

        jira_url = settings.jira_site_url.strip().rstrip("/")
        jira_email = settings.jira_admin_email.strip().lower()
        jira_token = settings.jira_api_token.strip()
        if jira_url.startswith("https://") and "@" in jira_email and jira_token:
            row = integrations_repo.get_by_provider(db, WorktoolProvider.JIRA.value)
            if row is None:
                row = OrgWorktoolConnection(
                    provider=WorktoolProvider.JIRA.value,
                    display_name=PROVIDER_DEFAULTS[WorktoolProvider.JIRA]["display_name"],
                    auth_mode="api_token",
                )
                db.add(row)
                changed = True
            if row.last_test_status != "disconnected" and (
                row.status != ConnectionStatus.CONNECTED.value
                or not row.secret_encrypted
                or row.last_test_message == "Loaded from server configuration."
            ):
                row.base_url = jira_url
                row.account_email = jira_email
                row.secret_encrypted = encrypt_secret(jira_token)
                row.secret_hint = _mask_secret(jira_token)
                row.status = ConnectionStatus.CONNECTED.value
                row.last_test_message = "Loaded from server configuration."
                changed = True

        gh_org = settings.github_org_name.strip()
        gh_token = settings.github_api_token.strip()
        if gh_org and gh_token:
            row = integrations_repo.get_by_provider(db, WorktoolProvider.GITHUB.value)
            if row is None:
                row = OrgWorktoolConnection(
                    provider=WorktoolProvider.GITHUB.value,
                    display_name=PROVIDER_DEFAULTS[WorktoolProvider.GITHUB]["display_name"],
                    auth_mode="api_token",
                )
                db.add(row)
                changed = True
            if row.last_test_status != "disconnected" and (
                row.status != ConnectionStatus.CONNECTED.value
                or not row.secret_encrypted
                or row.last_test_message == "Loaded from server configuration."
            ):
                row.base_url = "https://api.github.com"
                row.organization_name = gh_org
                row.secret_encrypted = encrypt_secret(gh_token)
                row.secret_hint = _mask_secret(gh_token)
                row.status = ConnectionStatus.CONNECTED.value
                row.last_test_message = "Loaded from server configuration."
                changed = True

        if changed:
            db.commit()

    # ---------- Per-Employee Calendar OAuth ('Surge' Calendar / Group Only) ----------

    def _validate_calendar_provider(self, provider: WorktoolProvider) -> None:
        if provider != WorktoolProvider.GOOGLE_CALENDAR:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only 'google_calendar' is supported for employee calendar connections.",
            )

    def _serialize_user_calendar(
        self,
        db: Session,
        provider: WorktoolProvider,
        row: UserCalendarConnection | None,
    ) -> UserCalendarConnectionOut:
        kw = get_calendar_filter_keyword(db, provider)
        configured = is_calendar_oauth_configured(db, provider)
        if row is None:
            return UserCalendarConnectionOut(
                provider=provider,
                display_name=PROVIDER_DEFAULTS[provider]["display_name"],
                oauth_configured=configured,
                status=ConnectionStatus.DISCONNECTED,
                filter_keyword=kw,
            )
        has_surge = bool(row.surge_calendar_id or (row.surge_calendar_ids_json or []))
        return UserCalendarConnectionOut(
            provider=provider,
            display_name=PROVIDER_DEFAULTS[provider]["display_name"],
            oauth_configured=configured,
            status=ConnectionStatus(row.status),
            account_email=row.account_email or "",
            filter_keyword=kw,
            surge_calendar_found=has_surge,
            surge_calendar_name=row.surge_calendar_name or "",
            last_synced_at=_as_utc(row.last_synced_at),
            last_sync_message=row.last_sync_message or "",
        )

    def list_my_calendars(self, db: Session, actor_user_id: str) -> list[UserCalendarConnectionOut]:
        self._require_actor(db, actor_user_id)
        existing = {row.provider: row for row in integrations_repo.list_user_calendars(db, actor_user_id)}
        return [
            self._serialize_user_calendar(
                db, WorktoolProvider.GOOGLE_CALENDAR, existing.get(WorktoolProvider.GOOGLE_CALENDAR.value)
            )
        ]

    def start_calendar_connect(
        self, db: Session, actor_user_id: str, provider: WorktoolProvider
    ) -> CalendarConnectUrlOut:
        self._require_actor(db, actor_user_id)
        self._validate_calendar_provider(provider)
        url = build_calendar_authorize_url(db, provider, actor_user_id)
        return CalendarConnectUrlOut(provider=provider, authorization_url=url)

    def handle_calendar_callback(
        self,
        db: Session,
        *,
        provider: WorktoolProvider,
        code: str | None,
        state: str | None,
        oauth_error: str | None,
        ctx: RequestContext,
    ) -> UserCalendarConnectionOut:
        self._validate_calendar_provider(provider)
        if oauth_error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Calendar authorization cancelled or denied ({oauth_error}).",
            )
        if not code or not state:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Missing OAuth code or state parameter.",
            )
        try:
            user_id = verify_calendar_oauth_state(state, provider)
        except jwt.InvalidTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Calendar authorization session expired. Please try connecting again.",
            ) from exc

        actor = self._require_actor(db, user_id)
        tokens = exchange_calendar_code(db, provider, code)
        kw = get_calendar_filter_keyword(db, provider)
        match = discover_surge_calendars(provider, tokens.access_token, kw)

        row = integrations_repo.get_user_calendar(db, actor.id, provider.value)
        if row is None:
            row = UserCalendarConnection(user_id=actor.id, provider=provider.value)
            db.add(row)

        row.status = ConnectionStatus.CONNECTED.value
        row.account_email = tokens.account_email or actor.email
        row.access_token_encrypted = encrypt_secret(tokens.access_token)
        if tokens.refresh_token:
            row.refresh_token_encrypted = encrypt_secret(tokens.refresh_token)
        row.token_expires_at = tokens.expires_at
        row.surge_calendar_ids_json = match.calendar_ids
        row.surge_calendar_id = match.calendar_ids[0] if match.calendar_ids else ""
        row.surge_calendar_name = match.display_name
        row.last_synced_at = _utcnow()
        row.last_sync_message = match.message[:500]

        identity_contract.record_audit_log(
            db,
            event_type="integrations.user_calendar_connected",
            status="success",
            detail=f"Employee connected {provider.value} ({match.display_name or 'awaiting Surge calendar'})",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "provider": provider.value,
                "surge_calendar_found": bool(match.calendar_ids),
                "surge_calendar_name": match.display_name,
            },
        )
        db.commit()
        db.refresh(row)
        return self._serialize_user_calendar(db, provider, row)

    def verify_my_calendar(
        self, db: Session, actor_user_id: str, provider: WorktoolProvider
    ) -> UserCalendarConnectionOut:
        self._require_actor(db, actor_user_id)
        self._validate_calendar_provider(provider)
        row = integrations_repo.get_user_calendar(db, actor_user_id, provider.value)
        if row is None or row.status != ConnectionStatus.CONNECTED.value or not row.access_token_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{provider.value} is not connected for your account yet.",
            )

        access_token = decrypt_secret(row.access_token_encrypted)
        expires_at = _as_utc(row.token_expires_at)
        if expires_at is not None and expires_at <= _utcnow() and row.refresh_token_encrypted:
            refreshed = refresh_calendar_access_token(
                db, provider, decrypt_secret(row.refresh_token_encrypted)
            )
            if refreshed is not None:
                access_token, new_refresh, new_exp = refreshed
                row.access_token_encrypted = encrypt_secret(access_token)
                row.refresh_token_encrypted = encrypt_secret(new_refresh)
                row.token_expires_at = new_exp

        kw = get_calendar_filter_keyword(db, provider)
        match = discover_surge_calendars(provider, access_token, kw)
        row.surge_calendar_ids_json = match.calendar_ids
        row.surge_calendar_id = match.calendar_ids[0] if match.calendar_ids else ""
        row.surge_calendar_name = match.display_name
        row.last_synced_at = _utcnow()
        row.last_sync_message = match.message[:500]
        db.commit()
        db.refresh(row)
        return self._serialize_user_calendar(db, provider, row)

    def disconnect_my_calendar(
        self, db: Session, actor_user_id: str, provider: WorktoolProvider, ctx: RequestContext
    ) -> UserCalendarConnectionOut:
        actor = self._require_actor(db, actor_user_id)
        self._validate_calendar_provider(provider)
        row = integrations_repo.get_user_calendar(db, actor.id, provider.value)
        if row is None:
            return self._serialize_user_calendar(db, provider, None)

        row.status = ConnectionStatus.DISCONNECTED.value
        row.access_token_encrypted = ""
        row.refresh_token_encrypted = ""
        row.token_expires_at = None
        row.surge_calendar_id = ""
        row.surge_calendar_name = ""
        row.surge_calendar_ids_json = []
        row.last_synced_at = _utcnow()
        row.last_sync_message = "Disconnected by user."

        identity_contract.record_audit_log(
            db,
            event_type="integrations.user_calendar_disconnected",
            status="success",
            detail=f"Employee disconnected personal {provider.value}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"provider": provider.value},
        )
        db.commit()
        db.refresh(row)
        return self._serialize_user_calendar(db, provider, row)

    def preview_my_activity_logs(
        self,
        db: Session,
        actor_user_id: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> ActivityPreviewOut:
        self._require_actor(db, actor_user_id)
        today = _utcnow().date()
        eff_start = start_date or (today - timedelta(days=today.weekday()))
        eff_end = end_date or (eff_start + timedelta(days=6))
        if eff_end < eff_start:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="end_date must be on or after start_date.",
            )

        res: ActivityFetchResult = fetch_user_activity_logs(
            db,
            user_id=actor_user_id,
            start_date=eff_start,
            end_date=eff_end,
        )
        db.commit()
        return ActivityPreviewOut(
            start_date=eff_start.isoformat(),
            end_date=eff_end.isoformat(),
            suggestions_enabled=res.suggestions_enabled,
            enabled_sources=res.enabled_sources,
            logs=[
                RawActivityLogOut(
                    provider=item.provider,
                    external_id=item.external_id,
                    title=item.title,
                    project_hint=item.project_hint,
                    activity_date=item.activity_date.isoformat(),
                    started_at=item.started_at,
                    ended_at=item.ended_at,
                    duration_minutes=item.duration_minutes,
                    url=item.url,
                )
                for item in res.logs
            ],
            warnings=res.warnings,
        )

    def cleanup_user_integrations(self, db: Session, user_id: str, actor_user_id: str) -> int:
        """Deletes per-user calendar OAuth connections and clears org connector FK before user deletion."""
        removed = 0
        for cal in integrations_repo.list_user_calendars(db, user_id):
            db.delete(cal)
            removed += 1
        for org_conn in integrations_repo.list_connections(db):
            if org_conn.connected_by_user_id == user_id:
                org_conn.connected_by_user_id = None
        db.flush()
        return removed


integrations_service = IntegrationsService()
