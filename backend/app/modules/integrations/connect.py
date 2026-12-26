"""
"Connect GitHub / Jira": the employee proves which tool account is theirs with OAuth, once.
"Connect Google Calendar" (US34): the same flow, to keep reading the employee's own calendar.

The provider's access token is used for one identity call and then dropped: never stored, logged or audited.
Google is the one exception: its refresh token is stored, encrypted, until the person disconnects or leaves.
The OAuth state is a nonce bound to the starting browser by a short-lived signed httpOnly cookie.
"""

import hmac
import logging
import secrets
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import create_access_token, decode_access_token, decrypt_secret, encrypt_secret
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations import google_calendar
from app.modules.integrations.models import CalendarConnection
from app.modules.integrations.repository import integrations_repo
from app.modules.projects.contracts import projects_contract

logger = logging.getLogger(__name__)

COOKIE_PATH = "/api/integrations"
COOKIE_MAX_AGE = 600
GOOGLE = "google"
GOOGLE_SYNC_SOURCE = "google_calendar"  # the live calendar in integrations_sync_states
CALENDAR_OFF = "Calendar collection is switched off in your privacy settings. Turn it on to "
_TOKEN_TYPE = "oauth_connect"  # never accepted as an access token, and vice versa

_PROVIDERS = {
    "github": {
        "settings": "github",
        "authorize": "https://github.com/login/oauth/authorize",
        "params": {"scope": "", "allow_signup": "false"},
        "token": "https://github.com/login/oauth/access_token",
        "me": "https://api.github.com/user",
    },
    "jira": {
        "settings": "atlassian",
        "authorize": "https://auth.atlassian.com/authorize",
        "params": {"audience": "api.atlassian.com", "scope": "read:me", "response_type": "code", "prompt": "consent"},
        "token": "https://auth.atlassian.com/oauth/token",
        "me": "https://api.atlassian.com/me",
    },
    GOOGLE: {
        "settings": "google",
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        # offline + consent: without both, Google leaves the refresh token out on a second connect.
        "params": {"scope": google_calendar.READ_SCOPE, "response_type": "code", "access_type": "offline",
                   "prompt": "consent"},
    },
}


class _Failed(Exception):
    """Carries the short code shown to the user; never the provider's own error text."""


def cookie_name(provider: str) -> str:
    return f"surge_connect_{provider}"  # one per provider, so starting GitHub does not break a Jira flow


def _require_provider(provider: str) -> dict:
    if provider not in _PROVIDERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown tool.")
    return _PROVIDERS[provider]


def _credentials(settings: Settings, provider: str) -> tuple[str, str]:
    prefix = _PROVIDERS[provider]["settings"]
    return getattr(settings, f"{prefix}_oauth_client_id"), getattr(settings, f"{prefix}_oauth_client_secret")


def is_available(provider: str) -> bool:
    return all(_credentials(get_settings(), provider))


def _redirect_uri(settings: Settings, provider: str) -> str:
    return f"{settings.app_base_url.rstrip('/')}/api/integrations/{provider}/connect/callback"


def start(db: Session, user_id: str, session_id: str, provider: str) -> tuple[str, str]:
    """(authorize URL, signed cookie value) for an already authenticated user and their login session."""
    config = _require_provider(provider)
    settings = get_settings()
    if not is_available(provider):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Connecting {provider} is not set up.")
    if provider == GOOGLE and not identity_contract.get_privacy_flags(db, user_id).calendar_enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CALENDAR_OFF + "connect.")
    client_id, _ = _credentials(settings, provider)
    nonce = secrets.token_urlsafe(32)
    cookie, _ = create_access_token(
        user_id,
        {"type": _TOKEN_TYPE, "provider": provider, "nonce": nonce, "sid": session_id},
        expires_minutes=COOKIE_MAX_AGE // 60,
    )
    query = {"client_id": client_id, "redirect_uri": _redirect_uri(settings, provider), "state": nonce, **config["params"]}
    return f"{config['authorize']}?{urlencode(query)}", cookie


def _fetch_account(settings: Settings, provider: str, code: str) -> tuple[str, str | None]:
    """Exchange the code, read the account once, drop the token. Returns (handle, email)."""
    config = _PROVIDERS[provider]
    client_id, client_secret = _credentials(settings, provider)
    exchange = {"client_id": client_id, "client_secret": client_secret, "code": code,
                "redirect_uri": _redirect_uri(settings, provider)}
    try:
        with httpx.Client(timeout=10) as client:
            if provider == "github":
                resp = client.post(config["token"], data=exchange, headers={"Accept": "application/json"})
            else:
                resp = client.post(config["token"], json={"grant_type": "authorization_code", **exchange})
            resp.raise_for_status()
            # GitHub answers a bad code with 200 and {"error": ...}: only an access_token counts.
            token = resp.json().get("access_token")
            if not isinstance(token, str) or not token:
                raise _Failed("exchange")
            me = client.get(config["me"], headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
            me.raise_for_status()
            body = me.json()
    except (httpx.HTTPError, ValueError, AttributeError) as exc:  # network, status, non-JSON or non-object body
        logger.warning("OAuth connect to %s failed: %s", provider, type(exc).__name__)
        raise _Failed("exchange") from None
    if not isinstance(body, dict):
        raise _Failed("exchange")
    if provider == "github":
        # shortcut: only the login is kept (no column for GitHub's numeric id), so a GitHub rename breaks
        # matching until IT corrects the handle; upgrade = add an external_id column with a migration.
        handle, email = body.get("login"), None
    else:
        if body.get("account_type") != "atlassian" or body.get("account_status") != "active":
            raise _Failed("inactive")
        handle, email = body.get("account_id"), body.get("email")
    if not isinstance(handle, str) or not handle.strip() or len(handle) > 255:
        raise _Failed("exchange")
    if not isinstance(email, str) or not 3 <= len(email) <= 255 or "@" not in email:
        email = None
    return handle, email


def _require_may_connect_calendar(db: Session, user_id: str, session_id: str) -> UserSummaryDTO:
    user = identity_contract.get_user_summary(db, user_id)
    if user is None or not user.is_active:
        raise _Failed("user_inactive")
    if not identity_contract.session_is_active(db, session_id, user_id):
        raise _Failed("state")
    if not identity_contract.get_privacy_flags(db, user_id).calendar_enabled:
        raise _Failed("collection_off")
    return user


def _connect_calendar(db: Session, settings: Settings, user_id: str, session_id: str, code: str, ctx: RequestContext) -> None:
    _require_may_connect_calendar(db, user_id, session_id)
    db.commit()  # no open transaction while waiting for Google
    try:
        refresh_token, scopes = google_calendar.exchange_code(code, _redirect_uri(settings, GOOGLE))
    except google_calendar.GoogleFailed as exc:
        logger.warning("OAuth connect to google failed: %s", exc)
        raise _Failed("exchange") from None
    if not refresh_token:
        raise _Failed("exchange")
    if google_calendar.READ_SCOPE not in scopes.split():
        raise _Failed("scope")  # Google lets people untick a permission
    # Google may have taken seconds: the person may have signed out, left or switched collection off meanwhile.
    user = _require_may_connect_calendar(db, user_id, session_id)
    row = integrations_repo.get_calendar_connection(db, user_id=user_id, for_update=True)
    if row is None:
        row = CalendarConnection(user_id=user_id)
        integrations_repo.add_calendar_connection(db, row)
    # The old token is not revoked: at Google that would end the access just given, if it is the same account.
    row.connection_id, row.connected_at = str(uuid.uuid4()), datetime.now(timezone.utc)
    row.refresh_token_encrypted, row.scopes = encrypt_secret(refresh_token), scopes
    # Read the whole period next. The links stay, so that read also withdraws what was deleted in Google meanwhile.
    # shortcut: with another Google account it withdraws the old account's meetings of the period too (confirmed
    # lines stay); telling accounts apart needs a wider scope, add it if people switch accounts without disconnecting.
    row.sync_token = row.period_start = None
    integrations_repo.delete_sync_state(db, user_id=user_id, source=GOOGLE_SYNC_SOURCE)
    try:
        _audit_calendar(db, user, ctx, "calendar.connected", "Connected their own Google Calendar")
        db.commit()
    except IntegrityError:  # two first connects at once: the other one won
        db.rollback()
        raise _Failed("exchange") from None
    # A deactivation committed since the check above found no connection to delete.
    user = identity_contract.get_user_summary(db, user_id)
    if user is None or not user.is_active:
        disconnect_calendar(db, user_id)
        raise _Failed("user_inactive")


def forget_calendar(db: Session, user_id: str) -> str | None:
    """Deletes the connection without committing; its encrypted token, or None when there was none."""
    row = integrations_repo.get_calendar_connection(db, user_id=user_id, for_update=True)
    if row is None:
        return None
    integrations_repo.delete_calendar_links(db, user_id=user_id)
    integrations_repo.delete_sync_state(db, user_id=user_id, source=GOOGLE_SYNC_SOURCE)
    integrations_repo.delete_calendar_connection(db, row)
    return row.refresh_token_encrypted


def disconnect_calendar(
    db: Session, user_id: str, *, actor: UserSummaryDTO | None = None, ctx: RequestContext | None = None
) -> None:
    """Deletes the token first, then asks Google to end the access. Evidence already collected stays."""
    encrypted = forget_calendar(db, user_id)
    if encrypted is None:
        return
    if actor and ctx:
        _audit_calendar(db, actor, ctx, "calendar.disconnected", "Disconnected their own Google Calendar")
    db.commit()
    try:
        token = decrypt_secret(encrypted)
    except ValueError:  # TOKEN_ENCRYPTION_KEY was changed: nothing left to revoke with
        return
    google_calendar.revoke(token)


def _audit_calendar(db: Session, user: UserSummaryDTO, ctx: RequestContext, event_type: str, detail: str) -> None:
    identity_contract.record_audit_log(
        db, event_type=event_type, status="success", detail=detail, actor_user_id=user.id, actor_email=user.email,
        target_user_id=user.id, ip_address=ctx.ip_address, user_agent=ctx.user_agent)


def finish(
    db: Session, provider: str, cookie: str | None, *, code: str, state: str, error: str, ctx: RequestContext
) -> str:
    """Where to send the browser: the app with ?connected=<provider> or ?connect_error=<code>."""
    _require_provider(provider)
    settings = get_settings()
    base = settings.app_base_url.rstrip("/")
    try:
        if error:
            raise _Failed("denied")
        try:
            claims = decode_access_token(cookie or "", _TOKEN_TYPE)
        except jwt.InvalidTokenError:
            raise _Failed("state") from None
        nonce = claims.get("nonce")
        # Bytes: compare_digest refuses non-ASCII str, and state comes from the query string.
        if (
            claims.get("provider") != provider
            or not isinstance(nonce, str)
            or not hmac.compare_digest(nonce.encode(), state.encode())
        ):
            raise _Failed("state")
        # Logging out (or the session being revoked) before the callback cancels the connect.
        sid = claims.get("sid")
        if not isinstance(sid, str) or not identity_contract.session_is_active(db, sid, claims.get("sub", "")):
            raise _Failed("state")
        if not code:
            raise _Failed("denied")
        if not is_available(provider):
            raise _Failed("exchange")
        if provider == GOOGLE:
            _connect_calendar(db, settings, claims.get("sub", ""), sid, code, ctx)
            return f"{base}/?{urlencode({'connected': provider})}"
        user = identity_contract.get_user_summary(db, claims.get("sub", ""))
        if user is None or not user.is_active:
            raise _Failed("user_inactive")
        handle, email = _fetch_account(settings, provider, code)
        refusal = projects_contract.link_self_connected_identity(
            db, user_id=user.id, provider=provider, handle=handle, email=email, ctx=ctx
        )
        if refusal:
            raise _Failed(refusal)  # "taken" (someone else's) or "mismatch" (they already linked another)
    except _Failed as failed:
        return f"{base}/?{urlencode({'connect_error': str(failed)})}"
    return f"{base}/?{urlencode({'connected': provider})}"
