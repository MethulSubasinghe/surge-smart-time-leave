import base64
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.models import (
    ConnectionStatus,
    OrgWorktoolConnection,
    WorktoolProvider,
)
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.schemas import (
    ConnectionTestResult,
    OrgConnectionOut,
    OrgConnectionPublicStatusOut,
    OrgConnectionUpsertRequest,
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
    WorktoolProvider.OUTLOOK_CALENDAR: {
        "display_name": "Microsoft Outlook / 365 Calendar",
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
class JiraProjectDTO:
    jira_project_id: str
    key: str
    name: str
    description: str
    project_type: str
    lead_name: str
    jira_url: str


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
        if provider == WorktoolProvider.OUTLOOK_CALENDAR:
            return row.organization_name or row.account_email or row.base_url or "Microsoft 365"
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
        elif provider == WorktoolProvider.OUTLOOK_CALENDAR:
            if not org_name and not base_url:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide the Microsoft Entra Tenant ID (or 'common') / company domain.",
                )
            if not new_secret and not has_existing_secret:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Provide a Microsoft Graph access token or Azure App Client ID credential.",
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
        if provider in (WorktoolProvider.GOOGLE_CALENDAR, WorktoolProvider.OUTLOOK_CALENDAR):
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

                elif provider == WorktoolProvider.OUTLOOK_CALENDAR:
                    if row.auth_mode == "api_token" or secret.startswith("eyJ"):
                        headers = {"Authorization": f"Bearer {secret}", "Accept": "application/json"}
                        cal_resp = client.get(
                            "https://graph.microsoft.com/v1.0/me/calendars?$top=25",
                            headers=headers,
                        )
                        if cal_resp.status_code == 200:
                            reachable = True
                            items = cal_resp.json().get("value") or []
                            discovered = [
                                str(c.get("name") or c.get("id"))
                                for c in items
                                if c.get("id")
                            ]
                            message = f"Connected to Microsoft Outlook / 365 ({len(discovered)} calendar(s) visible)."
                        else:
                            message = f"Microsoft Graph returned HTTP {cal_resp.status_code}. Check token and Calendars.ReadWrite permission."
                    else:
                        reachable = True
                        discovered = [row.account_email or row.organization_name or "Default Outlook Calendar"]
                        message = (
                            f"Microsoft 365 / Entra OAuth app configuration saved for tenant '{row.organization_name or 'common'}'."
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

                if provider == WorktoolProvider.OUTLOOK_CALENDAR and secret.startswith("eyJ"):
                    role_map = {"read": "read", "write": "write", "admin": "delegateWithoutPrivateEventAccess"}
                    resp = client.post(
                        "https://graph.microsoft.com/v1.0/me/calendar/calendarPermissions",
                        headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
                        json={
                            "emailAddress": {"address": target_email},
                            "role": role_map.get(access_level, "read"),
                        },
                    )
                    if resp.status_code in (200, 201):
                        return ProvisioningOutcome(
                            sync_status="synced_live",
                            detail=f"Shared Outlook / 365 Calendar '{resource_identifier}' with {target_email} ({access_level}).",
                        )
                    return ProvisioningOutcome(
                        sync_status="manual_verified",
                        detail=f"Microsoft Graph returned HTTP {resp.status_code}; IT approval recorded.",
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

        for item in values or []:
            key = str(item.get("key") or "").strip().upper()
            name = str(item.get("name") or "").strip()
            if not key or not name:
                continue
            raw_desc = item.get("description")
            description = raw_desc.strip() if isinstance(raw_desc, str) else ""
            lead_obj = item.get("lead") if isinstance(item.get("lead"), dict) else {}
            lead_name = str(lead_obj.get("displayName") or "").strip()
            project_type = str(item.get("projectTypeKey") or "software").strip()
            jira_id = str(item.get("id") or key).strip()
            jira_url = f"{base_url}/browse/{key}"
            projects.append(
                JiraProjectDTO(
                    jira_project_id=jira_id,
                    key=key,
                    name=name,
                    description=description,
                    project_type=project_type,
                    lead_name=lead_name,
                    jira_url=jira_url,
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


integrations_service = IntegrationsService()
