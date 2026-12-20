"""
"Connect GitHub / Jira": the employee proves which tool account is theirs with OAuth, once.

The provider's access token is used for one identity call and then dropped: never stored, logged or audited.
The OAuth state is a nonce bound to the starting browser by a short-lived signed httpOnly cookie.
"""

import hmac
import logging
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import create_access_token, decode_access_token
from app.modules.identity.contracts import identity_contract
from app.modules.identity.service import RequestContext
from app.modules.projects.contracts import projects_contract

logger = logging.getLogger(__name__)

COOKIE_PATH = "/api/integrations"
COOKIE_MAX_AGE = 600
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


def start(user_id: str, session_id: str, provider: str) -> tuple[str, str]:
    """(authorize URL, signed cookie value) for an already authenticated user and their login session."""
    config = _require_provider(provider)
    settings = get_settings()
    if not is_available(provider):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Connecting {provider} is not set up.")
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
