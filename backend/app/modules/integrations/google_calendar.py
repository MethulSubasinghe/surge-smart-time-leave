"""
The only code that talks to Google (US34). Fixed hosts, no redirects, no database.

Every call has one total time limit. Tokens and Google's own error text never leave this module in a log line,
an exception or a result; the refresh token goes back to connect.py once, to be stored encrypted.
"""

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.modules.integrations.calendar_events import storable
from app.modules.integrations.models import SyncErrorCode

logger = logging.getLogger(__name__)
# httpx writes every address at INFO, and the address of a sync holds the person's sync token.
logging.getLogger("httpx").setLevel(logging.WARNING)

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
READ_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned.readonly"

LIMIT_SECONDS = 5
# Only what the matching rules read: no guest list, place or link. maxAttendees=1 leaves the person's own answer.
_LIST_PARAMS = {
    "singleEvents": "true",
    "maxAttendees": "1",
    "maxResults": "2500",
    "fields": "nextPageToken,nextSyncToken,items(id,iCalUID,status,summary,description,start,end,endTimeUnspecified,"
              "recurringEventId,originalStartTime,organizer/self,attendees(self,responseStatus),attendeesOmitted)",
}
_RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}

# httpx limits each step of a request, not the whole call, so calls run here and the caller stops waiting in time.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="google-calendar")


class GoogleFailed(Exception):
    def __init__(self, code: SyncErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


class _SyncTokenExpired(Exception):
    pass


@dataclass(frozen=True)
class Listing:
    items: list[dict]
    sync_token: str | None  # None when Google gave none: the next sync reads the whole period again
    complete: bool  # every meeting of the period, not only the changes


def _within_limit(call: Callable[[httpx.Client, float], object]):
    limit = LIMIT_SECONDS
    deadline = time.monotonic() + limit

    def work():
        with httpx.Client(timeout=limit, follow_redirects=False) as client:
            return call(client, deadline)

    future = _pool.submit(work)
    try:
        return future.result(timeout=limit)
    except FutureTimeout:
        future.cancel()
        raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE) from None


def _reasons(body) -> set[str]:
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, str):  # the token address
        return {error}
    errors = error.get("errors") if isinstance(error, dict) else None
    return {str(e.get("reason")) for e in errors if isinstance(e, dict)} if isinstance(errors, list) else set()


def _call(client: httpx.Client, deadline: float, method: str, url: str, **kwargs) -> dict:
    if time.monotonic() >= deadline:
        raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE)
    try:
        resp = client.request(method, url, **kwargs)
    except httpx.HTTPError:
        raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE) from None
    try:
        body = json.loads(resp.content, object_hook=storable)
    except (ValueError, RecursionError):
        body = None
    if resp.status_code == 200 and isinstance(body, dict):
        return body
    reasons = _reasons(body)
    if resp.status_code == 410 and url == EVENTS_URL:
        raise _SyncTokenExpired
    if resp.status_code == 429 or (resp.status_code == 403 and reasons & _RATE_REASONS):
        code = SyncErrorCode.GOOGLE_RATE_LIMITED
    elif "invalid_grant" in reasons or (resp.status_code == 401 and url == EVENTS_URL):
        code = SyncErrorCode.GOOGLE_ACCESS_ENDED
    elif resp.status_code == 403 and url == EVENTS_URL and "accessNotConfigured" not in reasons:
        code = SyncErrorCode.GOOGLE_PERMISSION
    elif 400 <= resp.status_code < 500:
        code = SyncErrorCode.GOOGLE_SETUP  # our own client id, secret or request, or a rule of the organisation
    else:
        code = SyncErrorCode.GOOGLE_UNAVAILABLE
    raise GoogleFailed(code)


def _token_request(client: httpx.Client, deadline: float, **data: str) -> tuple[str, dict]:
    settings = get_settings()
    body = _call(client, deadline, "POST", TOKEN_URL, data={
        "client_id": settings.google_oauth_client_id, "client_secret": settings.google_oauth_client_secret, **data})
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE)
    return token, body


def exchange_code(code: str, redirect_uri: str) -> tuple[str, str]:
    """(refresh token, granted scopes) for the code of a finished consent screen; "" for what Google left out."""
    _, body = _within_limit(lambda client, deadline: _token_request(
        client, deadline, grant_type="authorization_code", code=code, redirect_uri=redirect_uri))
    refresh_token, scopes = body.get("refresh_token"), body.get("scope")
    return (refresh_token if isinstance(refresh_token, str) else "", scopes if isinstance(scopes, str) else "")


def list_events(refresh_token_encrypted: str, sync_token: str | None, start: datetime, end: datetime) -> Listing:
    """
    The changes since sync_token, or every meeting between start and end when there is none or Google refuses it.
    All pages or a GoogleFailed: a listing that was cut off is never returned.
    """
    try:
        refresh_token = decrypt_secret(refresh_token_encrypted)
    except ValueError:  # TOKEN_ENCRYPTION_KEY was changed
        raise GoogleFailed(SyncErrorCode.GOOGLE_ACCESS_ENDED) from None
    period = {"timeMin": start.isoformat(), "timeMax": end.isoformat()}

    def pages(client: httpx.Client, deadline: float, headers: dict, first: dict) -> tuple[list[dict], str | None]:
        items, page = [], {}
        while True:
            body = _call(client, deadline, "GET", EVENTS_URL, headers=headers, params={**_LIST_PARAMS, **first, **page})
            found, next_sync, next_page = body.get("items"), body.get("nextSyncToken"), body.get("nextPageToken")
            if not isinstance(found, list) and not next_sync and not next_page:
                raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE)  # not a listing: it must not empty the calendar
            items += [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []
            if not next_page:
                return items, str(next_sync) if next_sync else None
            page = {"pageToken": str(next_page)}

    def work(client: httpx.Client, deadline: float) -> Listing:
        access_token, _ = _token_request(client, deadline, grant_type="refresh_token", refresh_token=refresh_token)
        headers = {"Authorization": f"Bearer {access_token}"}
        if sync_token:
            try:
                return Listing(*pages(client, deadline, headers, {"syncToken": sync_token}), complete=False)
            except _SyncTokenExpired:
                pass
        try:
            return Listing(*pages(client, deadline, headers, period), complete=True)
        except _SyncTokenExpired:  # no token was sent, so this says nothing we can act on
            raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE) from None

    return _within_limit(work)


def revoke(refresh_token: str) -> None:
    """Best effort. It ends everything the person allowed this app at Google, reading and writing alike."""
    try:
        _within_limit(lambda client, deadline: _call(client, deadline, "POST", REVOKE_URL, data={"token": refresh_token}))
    except Exception as exc:
        logger.warning("Google access was not revoked: %s", type(exc).__name__)
