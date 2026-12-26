"""
The only code that talks to Google (US34, US24). Fixed hosts, no redirects, no database.

Every call has one total time limit. Tokens and Google's own error text never leave this module in a log line,
an exception or a result; the refresh token goes back to connect.py once, to be stored encrypted.
"""

import json
import logging
import time
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.modules.integrations.calendar_events import storable
from app.modules.integrations.leave_events import OWNER_KEY, LeaveEvent, is_own_id
from app.modules.integrations.models import SyncErrorCode

logger = logging.getLogger(__name__)
# httpx writes every address at INFO, and the address of a sync holds the person's sync token.
logging.getLogger("httpx").setLevel(logging.WARNING)

TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
READ_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned.readonly"
WRITE_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"  # includes reading

LIMIT_SECONDS = 5
# Only what the matching rules read: no guest list, place or link. maxAttendees=1 leaves the person's own answer.
_LIST_PARAMS = {
    "singleEvents": "true",
    "maxAttendees": "1",
    "maxResults": "2500",
    "fields": "nextPageToken,nextSyncToken,items(id,iCalUID,status,summary,description,start,end,endTimeUnspecified,"
              "recurringEventId,originalStartTime,organizer/self,attendees(self,responseStatus),attendeesOmitted)",
}
# Our own entries, whatever their date; a repeating one comes once, as the person made it.
_OWN_PARAMS = {
    "maxResults": "2500",
    "fields": "kind,nextPageToken,items(id,status,summary,visibility,transparency,start,end,recurrence,"
              "extendedProperties/private)",
}
_RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"}

# httpx limits each step of a request, not the whole call, so calls run here and the caller stops waiting in time.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="google-calendar")


class GoogleFailed(Exception):
    def __init__(self, code: SyncErrorCode, *, still_running: bool = False) -> None:
        super().__init__(code.value)
        self.code = code
        self.still_running = still_running  # we stopped waiting; a request may still reach Google


class _SyncTokenExpired(Exception):
    pass


@dataclass(frozen=True)
class Listing:
    items: list[dict]
    sync_token: str | None  # None when Google gave none: the next sync reads the whole period again
    complete: bool  # every meeting of the period, not only the changes


def _within_limit(call: Callable[[httpx.Client, float], object], limit: float | None = None):
    limit = limit or LIMIT_SECONDS
    deadline = time.monotonic() + limit

    def work():
        with httpx.Client(timeout=limit, follow_redirects=False) as client:
            return call(client, deadline)

    future = _pool.submit(work)
    try:
        return future.result(timeout=limit)
    except FutureTimeout:
        future.cancel()
        raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE, still_running=True) from None


def _reasons(body) -> set[str]:
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, str):  # the token address
        return {error}
    errors = error.get("errors") if isinstance(error, dict) else None
    return {str(e.get("reason")) for e in errors if isinstance(e, dict)} if isinstance(errors, list) else set()


def _call(
    client: httpx.Client, deadline: float, method: str, url: str, *, known: Collection[int] = (), **kwargs
) -> dict | None:
    """The answer, or None when its status is one of `known`: refusals that the caller expects."""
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
    if method == "DELETE" and resp.status_code in (200, 204):  # its answer is empty
        return {}
    if resp.status_code in known:
        return None
    on_events = url.startswith(EVENTS_URL)
    reasons = _reasons(body)
    if resp.status_code == 410 and (method, url) == ("GET", EVENTS_URL):
        raise _SyncTokenExpired
    if resp.status_code == 429 or (resp.status_code == 403 and reasons & _RATE_REASONS):
        code = SyncErrorCode.GOOGLE_RATE_LIMITED
    elif "invalid_grant" in reasons or (resp.status_code == 401 and on_events):
        code = SyncErrorCode.GOOGLE_ACCESS_ENDED
    elif resp.status_code == 403 and on_events and "accessNotConfigured" not in reasons:
        code = SyncErrorCode.GOOGLE_PERMISSION
    elif on_events and resp.status_code in (404, 409, 410):  # changed between two of our requests
        code = SyncErrorCode.GOOGLE_UNAVAILABLE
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


def _decrypted(refresh_token_encrypted: str) -> str:
    try:
        return decrypt_secret(refresh_token_encrypted)
    except ValueError:  # TOKEN_ENCRYPTION_KEY was changed
        raise GoogleFailed(SyncErrorCode.GOOGLE_ACCESS_ENDED) from None


def _headers(client: httpx.Client, deadline: float, refresh_token: str) -> dict:
    access_token, _ = _token_request(client, deadline, grant_type="refresh_token", refresh_token=refresh_token)
    return {"Authorization": f"Bearer {access_token}"}


def _pages(client: httpx.Client, deadline: float, headers: dict, params: dict) -> tuple[list[dict], str | None]:
    items, page = [], {}
    while True:
        body = _call(client, deadline, "GET", EVENTS_URL, headers=headers, params={**params, **page})
        found, next_sync, next_page = body.get("items"), body.get("nextSyncToken"), body.get("nextPageToken")
        if not isinstance(found, list) and not next_sync and not next_page and not body.get("kind"):
            raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE)  # not a listing: it must not empty the calendar
        items += [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []
        if not next_page:
            return items, str(next_sync) if next_sync else None
        page = {"pageToken": str(next_page)}


def list_events(refresh_token_encrypted: str, sync_token: str | None, start: datetime, end: datetime) -> Listing:
    """
    The changes since sync_token, or every meeting between start and end when there is none or Google refuses it.
    All pages or a GoogleFailed: a listing that was cut off is never returned.
    """
    refresh_token = _decrypted(refresh_token_encrypted)
    period = {"timeMin": start.isoformat(), "timeMax": end.isoformat()}

    def work(client: httpx.Client, deadline: float) -> Listing:
        headers = _headers(client, deadline, refresh_token)
        if sync_token:
            try:
                return Listing(*_pages(client, deadline, headers, {**_LIST_PARAMS, "syncToken": sync_token}), complete=False)
            except _SyncTokenExpired:
                pass
        try:
            return Listing(*_pages(client, deadline, headers, {**_LIST_PARAMS, **period}), complete=True)
        except _SyncTokenExpired:  # no token was sent, so this says nothing we can act on
            raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE) from None

    return _within_limit(work)


def _owner(item: dict):
    properties = item.get("extendedProperties")
    private = properties.get("private") if isinstance(properties, dict) else None
    return private.get(OWNER_KEY) if isinstance(private, dict) else None


def write_events(
    refresh_token_encrypted: str, owner: str, plan: Callable[[dict[str, dict]], list[tuple[str, LeaveEvent | None]]],
    limit: float, done: dict[str, SyncErrorCode | None],
) -> None:
    """
    Reads the entries this app wrote for `owner`, asks `plan` what to change (event id, and what it must show
    or None to delete it), and does that. `done` gets None or the error of every change that was tried, also when this raises.
    One refused entry does not stop the others.
    """
    refresh_token = _decrypted(refresh_token_encrypted)

    def work(client: httpx.Client, deadline: float) -> None:
        headers = _headers(client, deadline, refresh_token)
        try:
            items, _ = _pages(
                client, deadline, headers, {**_OWN_PARAMS, "privateExtendedProperty": f"{OWNER_KEY}={owner}"})
        except _SyncTokenExpired:  # no token was sent
            raise GoogleFailed(SyncErrorCode.GOOGLE_UNAVAILABLE) from None
        # Not trusting the filter alone: nothing is deleted that does not say itself that it is this person's.
        present = {
            i["id"]: i for i in items
            if is_own_id(i.get("id")) and i.get("status") != "cancelled" and _owner(i) == owner}
        # The person may have added guests: we never send them mail.
        quiet = {"headers": headers, "params": {"sendUpdates": "none"}}
        for event_id, event in plan(present):
            url = f"{EVENTS_URL}/{event_id}"
            try:
                if event is None:
                    _call(client, deadline, "DELETE", url, known=(404, 410), **quiet)
                # 409: it is there after all, or it was deleted and Google keeps the id. A patch should
                # restore it (status is writable), but Google does not say so outright: check with a real account.
                elif event_id in present or _call(
                        client, deadline, "POST", EVENTS_URL, known=(409,), json=event.body(owner), **quiet) is None:
                    _call(client, deadline, "PATCH", url, json=event.changes(owner), **quiet)
                done[event_id] = None
            except GoogleFailed as exc:
                done[event_id] = exc.code
                if exc.code not in (SyncErrorCode.GOOGLE_SETUP, SyncErrorCode.GOOGLE_UNAVAILABLE):
                    raise  # the next one would get the same answer

    _within_limit(work, limit)


def revoke(refresh_token: str) -> None:
    """Best effort. It ends everything the person allowed this app at Google, reading and writing alike."""
    try:
        _within_limit(lambda client, deadline: _call(client, deadline, "POST", REVOKE_URL, data={"token": refresh_token}))
    except Exception as exc:
        logger.warning("Google access was not revoked: %s", type(exc).__name__)
