"""
Per-employee OAuth 2.0 helper for Google Calendar.

Strictly discovers and reads ONLY calendars matching Surge's configured
filter keyword (default: 'surge') so employees' personal calendar events are never read.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.modules.integrations.models import ConnectionStatus, WorktoolProvider
from app.modules.integrations.repository import integrations_repo

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_CALENDAR_SCOPE = "openid email https://www.googleapis.com/auth/calendar.readonly"


@dataclass(frozen=True)
class CalendarOAuthTokens:
    access_token: str
    refresh_token: str
    expires_at: datetime
    account_email: str


@dataclass(frozen=True)
class SurgeCalendarMatch:
    calendar_ids: list[str]
    display_name: str
    message: str


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_calendar_oauth_state(user_id: str, provider: WorktoolProvider) -> str:
    settings = get_settings()
    now = _utcnow()
    payload = {
        "purpose": "calendar_oauth_state",
        "sub": user_id,
        "provider": provider.value,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def verify_calendar_oauth_state(state: str, expected_provider: WorktoolProvider) -> str:
    settings = get_settings()
    payload = jwt.decode(
        state,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    if (
        payload.get("purpose") != "calendar_oauth_state"
        or payload.get("provider") != expected_provider.value
        or not payload.get("sub")
    ):
        raise jwt.InvalidTokenError("Invalid calendar OAuth state payload.")
    return str(payload["sub"])


def get_calendar_filter_keyword(db: Session, provider: WorktoolProvider) -> str:
    row = integrations_repo.get_by_provider(db, provider.value)
    if row and isinstance(row.config_json, dict):
        kw = str(row.config_json.get("calendar_filter_keyword") or "").strip()
        if kw:
            return kw
    return "surge"


def get_google_calendar_oauth_creds(db: Session) -> tuple[str, str, str]:
    settings = get_settings()
    client_id = settings.google_oauth_client_id.strip()
    client_secret = settings.google_oauth_client_secret.strip()
    redirect_uri = settings.google_calendar_redirect_uri.strip()

    if not client_id or not client_secret:
        row = integrations_repo.get_by_provider(db, WorktoolProvider.GOOGLE_CALENDAR.value)
        if row and row.status == ConnectionStatus.CONNECTED.value and row.auth_mode == "oauth2":
            if not client_id and row.secret_encrypted:
                client_id = decrypt_secret(row.secret_encrypted).strip()
            if not client_secret and row.secondary_secret_encrypted:
                client_secret = decrypt_secret(row.secondary_secret_encrypted).strip()

    return client_id, client_secret, redirect_uri


def is_calendar_oauth_configured(db: Session, provider: WorktoolProvider) -> bool:
    if provider == WorktoolProvider.GOOGLE_CALENDAR:
        cid, csec, _ = get_google_calendar_oauth_creds(db)
        return bool(cid and csec)
    return False


def build_calendar_authorize_url(
    db: Session, provider: WorktoolProvider, user_id: str
) -> str:
    if provider != WorktoolProvider.GOOGLE_CALENDAR:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported calendar provider '{provider.value}'.",
        )
    cid, csec, redirect_uri = get_google_calendar_oauth_creds(db)
    if not cid or not csec:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Calendar OAuth is not configured on the server yet.",
        )
    state = create_calendar_oauth_state(user_id, provider)
    params = urlencode(
        {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_CALENDAR_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    )
    return f"{GOOGLE_AUTH_URL}?{params}"


def exchange_calendar_code(
    db: Session, provider: WorktoolProvider, code: str
) -> CalendarOAuthTokens:
    if provider != WorktoolProvider.GOOGLE_CALENDAR:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported calendar provider.")
    try:
        with httpx.Client(timeout=12.0) as client:
            cid, csec, redirect_uri = get_google_calendar_oauth_creds(db)
            token_resp = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": cid,
                    "client_secret": csec,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Google Calendar token exchange failed (HTTP {token_resp.status_code}).",
                )
            tdata = token_resp.json()
            access_token = str(tdata.get("access_token") or "")
            refresh_token = str(tdata.get("refresh_token") or "")
            expires_in = int(tdata.get("expires_in") or 3600)
            if not access_token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Google did not return a Calendar access token.",
                )
            email = ""
            ui_resp = client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if ui_resp.status_code == 200:
                email = str(ui_resp.json().get("email") or "").strip().lower()
            return CalendarOAuthTokens(
                access_token=access_token,
                refresh_token=refresh_token,
                expires_at=_utcnow() + timedelta(seconds=max(60, expires_in - 60)),
                account_email=email,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Calendar OAuth network error: {exc.__class__.__name__}",
        ) from exc


def refresh_calendar_access_token(
    db: Session, provider: WorktoolProvider, refresh_token: str
) -> tuple[str, str, datetime] | None:
    if provider != WorktoolProvider.GOOGLE_CALENDAR or not refresh_token:
        return None
    try:
        with httpx.Client(timeout=10.0) as client:
            cid, csec, _ = get_google_calendar_oauth_creds(db)
            if not cid or not csec:
                return None
            resp = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": cid,
                    "client_secret": csec,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            new_access = str(data.get("access_token") or "")
            new_refresh = str(data.get("refresh_token") or refresh_token)
            expires_in = int(data.get("expires_in") or 3600)
            if not new_access:
                return None
            return new_access, new_refresh, _utcnow() + timedelta(seconds=max(60, expires_in - 60))
    except httpx.HTTPError:
        return None


def discover_surge_calendars(
    provider: WorktoolProvider,
    access_token: str,
    filter_keyword: str = "surge",
) -> SurgeCalendarMatch:
    """
    Discovers ONLY the employee's Google Calendar(s) matching `filter_keyword`
    (default 'surge', case-insensitive). Never falls back to personal primary calendars.
    """
    if provider != WorktoolProvider.GOOGLE_CALENDAR:
        return SurgeCalendarMatch(calendar_ids=[], display_name="", message="Unsupported calendar provider.")

    kw = (filter_keyword or "surge").strip().lower()
    matched_ids: list[str] = []
    matched_names: list[str] = []

    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                "https://www.googleapis.com/calendar/v3/users/me/calendarList",
                params={"maxResults": 100},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code != 200:
                return SurgeCalendarMatch(
                    calendar_ids=[],
                    display_name="",
                    message=f"Google Calendar API returned HTTP {resp.status_code}.",
                )
            for item in resp.json().get("items") or []:
                summary = str(item.get("summaryOverride") or item.get("summary") or "").strip()
                cal_id = str(item.get("id") or "").strip()
                if cal_id and kw in summary.lower():
                    matched_ids.append(cal_id)
                    matched_names.append(summary)

            if matched_ids:
                label = ", ".join(matched_names)
                return SurgeCalendarMatch(
                    calendar_ids=matched_ids,
                    display_name=label[:200],
                    message=f"Linked Google Calendar: {label}",
                )
            return SurgeCalendarMatch(
                calendar_ids=[],
                display_name="",
                message=(
                    f"Connected, but no Google Calendar named '{filter_keyword}' was found. "
                    f"Create a calendar named 'Surge' in Google Calendar to enable suggestions."
                ),
            )
    except httpx.HTTPError as exc:
        return SurgeCalendarMatch(
            calendar_ids=[],
            display_name="",
            message=f"Calendar API unreachable ({exc.__class__.__name__}).",
        )
