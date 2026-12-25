import hashlib
import hmac
import json
import logging
import re
import traceback
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException, status
from icalendar import Calendar, Event, vCalAddress
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dates import BUSINESS_TZ, business_date, business_today
from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations import connect
from app.modules.integrations.models import (
    ActivityLog,
    EvidenceEventType,
    EvidenceSource,
    MatchStatus,
    RecoveryAction,
    SyncErrorCode,
    SyncState,
)
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.schemas import (
    CalendarImportOut,
    DayPresenceOut,
    DiscardedCountOut,
    EvidenceAssignRequest,
    EvidenceOut,
    EvidencePresenceOut,
    ProjectPresenceOut,
    SourceInfoOut,
)
from app.modules.projects.contracts import ProjectSummaryDTO, projects_contract

logger = logging.getLogger(__name__)

_DETAIL_MAX = 1000
_STATUS_MAX = 100
CALENDAR_MAX_BYTES = 1024 * 1024
_UID_MAX = 150  # keeps calendar:<user id>:<UID>:<start> inside the 255-char external_event_id
_KEPT_PARTSTATS = {"ACCEPTED", "TENTATIVE", "NEEDS-ACTION"}

# Jira sends X-Hub-Signature as "<method>=<hex>"; anything but sha256 is refused.
_JIRA_DIGESTS = {"sha256": hashlib.sha256}

# What each source keeps and why, for the employee's privacy screen (US15-01); matches what _store / _import_event save.
_SOURCE_INFO = {
    EvidenceSource.CALENDAR.value: (
        "calendar_enabled",
        ["meeting start and end", "your response", "your email", "meeting title (private to you)"],
        "Suggest meeting lines on your timesheet.",
    ),
    EvidenceSource.GITHUB.value: (
        "github_enabled",
        ["repository", "commit, pull request or review time", "your GitHub username or commit email", "commit or pull request title (private to you)"],
        "Suggest development lines on your timesheet.",
    ),
    EvidenceSource.JIRA.value: (
        "jira_enabled",
        ["Jira project and issue key", "status change and its time", "your Jira account ID", "issue title (private to you)"],
        "Suggest development lines on your timesheet.",
    ),
}
_SOURCE_PURPOSE_NOTE = " Managers only see whether a project had evidence on a day, never titles or counts."

# source -> (projects resource kind, privacy flag that must be on)
_SOURCE_RULES = {
    EvidenceSource.GITHUB.value: ("github_repo", "github_enabled"),
    EvidenceSource.JIRA.value: ("jira_project", "jira_enabled"),
}

# Failed calendar import -> (HTTP status, message, what the person can do about it)
_IMPORT_FAILURES = {
    SyncErrorCode.FILE_TOO_LARGE: (
        status.HTTP_413_CONTENT_TOO_LARGE, "Calendar file is larger than 1 MB.", RecoveryAction.EXPORT_SHORTER_PERIOD),
    SyncErrorCode.NOT_A_CALENDAR: (
        status.HTTP_400_BAD_REQUEST, "File is not an iCalendar (.ics) calendar.", RecoveryAction.CHOOSE_ICS_FILE),
    SyncErrorCode.IMPORT_CONFLICT: (
        status.HTTP_409_CONFLICT, "Another import is running; try again.", RecoveryAction.TRY_AGAIN),
    SyncErrorCode.UNEXPECTED: (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "The import could not be finished. Try again: no meeting is added twice.", RecoveryAction.TRY_AGAIN),
}


class _ImportFailed(Exception):
    def __init__(self, code: SyncErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ---------- Signatures (pure, so the documented test vectors can be checked directly) ----------


def github_signature_ok(secret: str, raw: bytes, header: str) -> bool:
    """X-Hub-Signature-256 must equal 'sha256=' + hex HMAC-SHA256 of the raw body."""
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    # Compare bytes: compare_digest raises TypeError for non-ASCII str, which would be a 500.
    return hmac.compare_digest(expected.encode(), header.encode())


def jira_signature_ok(secret: str, raw: bytes, header: str) -> bool:
    """X-Hub-Signature is '<method>=<hex>'; unknown methods are rejected."""
    if not secret or not header:
        return False
    method, _, given = header.partition("=")
    digestmod = _JIRA_DIGESTS.get(method)
    if digestmod is None:
        return False
    expected = hmac.new(secret.encode(), raw, digestmod).hexdigest()
    return hmac.compare_digest(expected.encode(), given.encode())


# ---------- Payload extraction (only after the signature check) ----------


@dataclass(frozen=True)
class _Event:
    external_event_id: str
    event_type: str
    handle: str | None
    email: str | None
    resource_ref: str
    occurred_at: datetime
    detail: str
    status_from: str | None = None
    status_to: str | None = None
    assignee: str | None = None  # Jira assignee account id, only when it differs from the actor
    role: str | None = None  # set: one row for `handle` with this role, no actor row (Jira reassignment)


def _dig(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def _text(value, limit: int = _DETAIL_MAX) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _parse_iso(value) -> datetime | None:
    """GitHub ISO-8601 timestamp -> aware UTC; None when missing or malformed."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _as_utc(dt)


def _storable(obj: dict) -> dict:
    """Drop what PostgreSQL text cannot hold (NUL, half a surrogate pair): one would lose the whole delivery."""
    return {
        k: v.replace("\x00", "").encode(errors="ignore").decode() if isinstance(v, str) else v for k, v in obj.items()
    }


def _parse_json(raw: bytes) -> dict:
    try:
        payload = json.loads(raw, object_hook=_storable)  # every object, so every string _dig can reach
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Body is not JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Body is not a JSON object.")
    return payload


def _github_events(kind: str, p: dict) -> list[_Event]:
    repo = _text(_dig(p, "repository", "full_name")).lower()
    if not repo:
        return []

    if kind == "push":
        commits = _dig(p, "commits")
        events = []
        for c in commits if isinstance(commits, list) else []:
            sha, when = _dig(c, "id"), _parse_iso(_dig(c, "timestamp"))
            if not isinstance(sha, str) or when is None:
                continue
            # Each commit is matched to its own author: GitHub username first, then commit email.
            events.append(
                _Event(
                    external_event_id=f"{repo}:{sha}",
                    event_type=EvidenceEventType.COMMIT.value,
                    handle=_text(_dig(c, "author", "username")) or None,
                    email=_text(_dig(c, "author", "email")) or None,
                    resource_ref=repo,
                    occurred_at=when,
                    detail=_text(_dig(c, "message")),
                )
            )
        return events

    action = _dig(p, "action")
    if kind == "pull_request":
        pr = _dig(p, "pull_request")
        if action == "opened":
            suffix, when, actor = "opened", _dig(pr, "created_at"), _dig(p, "sender", "login")
        elif action == "closed" and _dig(pr, "merged") is True:
            suffix, when, actor = "merged", _dig(pr, "merged_at"), _dig(p, "sender", "login")
        else:
            return []
        number = _dig(pr, "number")
        if not isinstance(number, int):
            return []
        return _single(repo, f"pr:{number}:{suffix}", EvidenceEventType.PULL_REQUEST, actor, when, _dig(pr, "title"))

    if kind == "pull_request_review" and action == "submitted":
        review = _dig(p, "review")
        review_id = _dig(review, "id")
        if not isinstance(review_id, int):
            return []
        # submitted_at is nullable: _single skips a review without it.
        return _single(
            repo,
            f"review:{review_id}",
            EvidenceEventType.REVIEW,
            _dig(review, "user", "login"),
            _dig(review, "submitted_at"),
            _dig(p, "pull_request", "title"),
        )
    return []


def _single(repo: str, key: str, event_type: EvidenceEventType, actor, when, title) -> list[_Event]:
    occurred_at = _parse_iso(when)
    if not isinstance(actor, str) or not actor or occurred_at is None:
        return []
    return [
        _Event(
            external_event_id=f"{repo}:{key}",
            event_type=event_type.value,
            handle=actor,
            email=None,
            resource_ref=repo,
            occurred_at=occurred_at,
            detail=_text(title),
        )
    ]


def _jira_events(p: dict) -> list[_Event]:
    if _dig(p, "webhookEvent") != "jira:issue_updated":
        return []
    items = _dig(p, "changelog", "items")
    items = items if isinstance(items, list) else []
    item = next((i for i in items if _dig(i, "field") == "status"), None)
    # Changelog items for user fields carry account ids in from / to (fromString / toString are display names).
    reassigned = next((i for i in items if _dig(i, "field") == "assignee"), None)
    issue_key, account_id, ts = _dig(p, "issue", "key"), _dig(p, "user", "accountId"), _dig(p, "timestamp")
    if (item is None and reassigned is None) or not isinstance(issue_key, str) or type(ts) is not int:
        return []
    # timestamp: epoch MILLISECONDS. Atlassian's webhook docs show "timestamp": 1606480436302
    # (13 digits = 2020-11-27T12:33:56Z). Confirmed by a live Jira Cloud delivery on 2026-12-18.
    try:
        when = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return []
    # issue.fields.project.key is not in Atlassian's sample payload, so fall back to the key prefix.
    project_key = _dig(p, "issue", "fields", "project", "key")
    if not isinstance(project_key, str) or not project_key:
        project_key = issue_key.split("-", 1)[0]
    change_id = _dig(p, "changelog", "id")
    event_id = f"jira:{issue_key}:{change_id if change_id is not None else ts}"
    detail = _text(f"{issue_key} {_text(_dig(p, 'issue', 'fields', 'summary'))}".strip())
    if item is None:
        # Reassigned with no status change while In Progress: the old assignee's window closes and the new
        # one's opens here. Both are assignee rows (never points); the person who reassigned gets nothing.
        status_name = _text(_dig(p, "issue", "fields", "status", "name"), _STATUS_MAX)
        if status_name.casefold() != "in progress":
            return []
        handover = [(":from", reassigned.get("from"), status_name, None), (":to", reassigned.get("to"), None, status_name)]
        return [
            _Event(
                external_event_id=event_id + suffix,
                event_type=EvidenceEventType.ISSUE_TRANSITION.value,
                handle=account,
                email=None,
                resource_ref=project_key.upper(),
                occurred_at=when,
                detail=detail,
                status_from=status_from,
                status_to=status_to,
                role="assignee",
            )
            for suffix, account, status_from, status_to in handover
            if isinstance(account, str) and account
        ]
    if not isinstance(account_id, str):
        return []
    # issue.fields.assignee is a user object, or null when the issue is unassigned.
    assignee = _dig(p, "issue", "fields", "assignee", "accountId")
    return [
        _Event(
            external_event_id=event_id,
            event_type=EvidenceEventType.ISSUE_TRANSITION.value,
            handle=account_id,
            email=None,
            resource_ref=project_key.upper(),
            occurred_at=when,
            detail=detail,
            status_from=_text(item.get("fromString"), _STATUS_MAX) or None,
            status_to=_text(item.get("toString"), _STATUS_MAX) or None,
            assignee=assignee if isinstance(assignee, str) and assignee and assignee != account_id else None,
        )
    ]


def _calendar_utc(value: datetime) -> datetime:
    """
    Calendar instant -> aware UTC. Floating (naive) times are the employee's local time; users have
    no timezone field yet, so every employee is assumed to be in Asia/Colombo (BUSINESS_TZ).
    An unknown TZID also parses as naive and is read the same way.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=BUSINESS_TZ)
    return value.astimezone(timezone.utc)


def _first(value):
    """icalendar returns a list when a property is repeated (two SUMMARY lines): use the first."""
    return value[0] if isinstance(value, list) and value else value


def _mentions(text: str, term: str) -> bool:
    """Case-insensitive whole-word match ('TECH-NOVA' does not match 'TECH-NOVAX')."""
    return bool(term) and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def _week_bounds(week_start: date) -> tuple[list[date], datetime, datetime]:
    """Saturday-Friday business week: its days and the UTC instants [start, end)."""
    if week_start.weekday() != 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="week_start must be a Saturday (weeks run Saturday to Friday).",
        )
    start = datetime.combine(week_start, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return [week_start + timedelta(days=i) for i in range(7)], start, start + timedelta(days=7)


def _manages(actor: UserSummaryDTO, project: ProjectSummaryDTO) -> bool:
    return (
        actor.is_leadership
        or project.project_manager_id == actor.id
        or (actor.is_sector_manager and project.department_code == actor.department_code)
    )


def _evidence_out(row: ActivityLog) -> EvidenceOut:
    return EvidenceOut(
        id=row.id,
        external_event_id=row.external_event_id,
        source=EvidenceSource(row.source),
        event_type=EvidenceEventType(row.event_type),
        external_actor=row.external_actor,
        resource_ref=row.resource_ref,
        occurred_at=_as_utc(row.occurred_at),
        ends_at=_as_utc(row.ends_at),
        response=row.response,
        status_from=row.status_from,
        status_to=row.status_to,
        role=row.role,
        detail=row.detail,
        project_id=row.project_id,
        match_status=MatchStatus(row.match_status),
    )


class IntegrationsService:
    """Signed webhook ingestion, evidence matching and the employee / manager evidence views."""

    # ---------- Webhooks ----------

    def ingest_github(self, db: Session, *, raw: bytes, headers: Mapping[str, str]) -> dict:
        self._verify(get_settings().github_webhook_secret, github_signature_ok, raw, headers.get("x-hub-signature-256", ""))
        delivery_id = self._delivery_id(headers.get("x-github-delivery"))
        if integrations_repo.delivery_exists(db, source=EvidenceSource.GITHUB.value, delivery_id=delivery_id):
            return {"status": "duplicate"}
        kind = headers.get("x-github-event", "")
        if kind == "ping":
            return {"status": "pong"}  # sent when the hook is created: store nothing
        events = _github_events(kind, _parse_json(raw))
        return self._store(db, source=EvidenceSource.GITHUB.value, delivery_id=delivery_id, events=events)

    def ingest_jira(self, db: Session, *, raw: bytes, headers: Mapping[str, str]) -> dict:
        self._verify(get_settings().jira_webhook_secret, jira_signature_ok, raw, headers.get("x-hub-signature", ""))
        delivery_id = self._delivery_id(headers.get("x-atlassian-webhook-identifier"))
        if integrations_repo.delivery_exists(db, source=EvidenceSource.JIRA.value, delivery_id=delivery_id):
            return {"status": "duplicate"}
        events = _jira_events(_parse_json(raw))
        return self._store(db, source=EvidenceSource.JIRA.value, delivery_id=delivery_id, events=events)

    def _verify(self, secret: str, check: Callable[[str, bytes, str], bool], raw: bytes, header: str) -> None:
        # An empty secret would make HMAC forgeable by anyone: refuse everything instead.
        if not secret:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Webhook secret is not configured.",
            )
        if not check(secret, raw, header):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing signature."
            )

    def _delivery_id(self, value: str | None) -> str:
        if not value or len(value) > 255:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Missing or invalid delivery id."
            )
        return value

    def _store(self, db: Session, *, source: str, delivery_id: str, events: list[_Event]) -> dict:
        kind, flag = _SOURCE_RULES[source]
        stored = 0
        try:
            for ev in events:
                event_id = ev.external_event_id
                # US32-02: replayed PR / review ids are ints, so the replay's delivery id marks them as demo instead.
                if delivery_id.startswith("demo-") and ":demo-" not in event_id:
                    event_id += ":demo-replay"
                assignee_event_id = f"{event_id}:assignee"
                # The same commit arrives again when a branch is pushed elsewhere.
                # shortcut: redelivery under a new id after a privacy change is ignored; revisit if Jira retries with fresh identifiers
                if integrations_repo.activity_exists(db, external_event_id=event_id) or (
                    ev.assignee and integrations_repo.activity_exists(db, external_event_id=assignee_event_id)
                ):
                    continue
                day = business_date(ev.occurred_at)
                user_id = projects_contract.find_user_by_external_handle(
                    db, provider=source, handle=ev.handle, email=ev.email
                )
                assignee_id = ev.assignee and projects_contract.find_user_by_external_handle(
                    db, provider=source, handle=ev.assignee, email=None
                )
                if user_id is None and ev.role is None:
                    integrations_repo.increment_discarded(db, day=day, source=source)  # an unknown assignee is not counted
                # Jira In Progress time belongs to the issue's assignee: when that is another linked person, the
                # actor's row is only activity and the assignee gets their own row. Otherwise one row as before.
                # (external_event_id, user, role, tool account); GitHub rows have no role.
                split = bool(assignee_id) and assignee_id != user_id
                role = ev.role or ("actor" if split else "both")
                rows = [(event_id, user_id, role, ev.handle or ev.email or "")]
                if split:
                    rows.append((assignee_event_id, assignee_id, "assignee", ev.assignee))
                for external_event_id, person_id, role, account in rows:
                    person = person_id and identity_contract.get_user_summary(db, person_id)
                    if not person or not person.is_active:
                        continue  # people who left keep their link, but nothing new is stored about them
                    if not getattr(identity_contract.get_privacy_flags(db, person_id), flag):
                        continue  # access is not consent: discard without counting
                    project_id, match_status = self._match(
                        db, user_id=person_id, kind=kind, ref=ev.resource_ref, at=ev.occurred_at
                    )
                    stored += self._add_row(
                        db,
                        ActivityLog(
                            source=source,
                            external_event_id=external_event_id,
                            event_type=ev.event_type,
                            external_actor=account,  # the person's own account, never the other party's
                            resource_ref=ev.resource_ref,
                            occurred_at=ev.occurred_at,
                            status_from=ev.status_from,
                            status_to=ev.status_to,
                            role=role if source == EvidenceSource.JIRA.value else None,
                            detail=ev.detail,
                            user_id=person_id,
                            project_id=project_id,
                            match_status=match_status,
                        ),
                    )
            integrations_repo.add_delivery(
                db, source=source, delivery_id=delivery_id, outcome="stored" if stored else "nothing_stored"
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            if integrations_repo.delivery_exists(db, source=source, delivery_id=delivery_id):
                return {"status": "duplicate"}  # a concurrent copy of this delivery won
            # Any other race: fail so the sender (Jira) retries; delivery dedupe makes that safe.
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Retry later.")
        return {"status": "ok"}

    def _add_row(self, db: Session, row: ActivityLog) -> int:
        """1 if stored, 0 if a concurrent delivery stored the same row first."""
        # Savepoint: a commit stored concurrently by another delivery skips only that commit.
        try:
            with db.begin_nested():
                integrations_repo.add_activity(db, row)
        except IntegrityError:
            if not integrations_repo.activity_exists(db, external_event_id=row.external_event_id):
                raise  # not a duplicate: outer handler answers 503 so the sender retries
            return 0
        return 1

    def _match(self, db: Session, *, user_id: str, kind: str, ref: str, at: datetime) -> tuple[str | None, str]:
        """
        Resource projects the person belonged to on that day and whose access was not revoked at that moment
        (US31): one = matched, none / several = employee picks.
        """
        resource_projects = {p.id for p in projects_contract.find_projects_for_resource(db, kind=kind, ref=ref)}
        # A person can hold several membership rows for one project: compare project ids.
        member_projects = {
            m.project_id for m in projects_contract.list_active_memberships(db, user_id=user_id, on_date=business_date(at))
        }
        candidates = resource_projects & member_projects
        if candidates:
            candidates -= projects_contract.list_revoked_project_ids(db, user_id=user_id, kind=kind, ref=ref, at=at)
        if len(candidates) == 1:
            return next(iter(candidates)), MatchStatus.MATCHED.value
        return None, (MatchStatus.AMBIGUOUS if candidates else MatchStatus.NEEDS_PROJECT).value

    # ---------- Calendar import (US16) ----------

    def import_calendar(self, db: Session, actor_user_id: str, data: bytes) -> CalendarImportOut:
        actor = self._get_actor_summary(db, actor_user_id)
        # The employee's own switch, not an access violation: plain 409, no rbac.denied audit row.
        if not identity_contract.get_privacy_flags(db, actor.id).calendar_enabled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Calendar collection is switched off in your privacy settings. Turn it on to import.",
            )
        try:
            cal = self._parse_calendar(data)
            counts = Counter(self._import_event(db, actor, ev) for ev in cal.events)
            self._record_sync(db, actor.id, None)  # same commit as the meetings: success means they are stored
            db.commit()
        except Exception as exc:
            db.rollback()
            if isinstance(exc, _ImportFailed):
                code = exc.code
            elif isinstance(exc, IntegrityError):  # a concurrent import stored the same row first
                code = SyncErrorCode.IMPORT_CONFLICT
            else:
                code = SyncErrorCode.UNEXPECTED
            if not isinstance(exc, _ImportFailed):
                # No message: a database error quotes the row, which holds meeting titles.
                logger.error("calendar import failed: %s\n%s", type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
            self._record_failure(db, actor.id, code)
            http_status, detail, _ = _IMPORT_FAILURES[code]
            raise HTTPException(status_code=http_status, detail=detail) from None
        return CalendarImportOut(**counts)

    def _parse_calendar(self, data: bytes) -> Calendar:
        if len(data) > CALENDAR_MAX_BYTES:
            raise _ImportFailed(SyncErrorCode.FILE_TOO_LARGE)
        try:
            cal = Calendar.from_ical(data.replace(b"\x00", b""))  # PostgreSQL text cannot hold NUL
        except Exception:  # untrusted bytes: any parser failure is a bad file (400), never a 500
            cal = None
        if not isinstance(cal, Calendar):  # a bare VEVENT parses as an Event
            raise _ImportFailed(SyncErrorCode.NOT_A_CALENDAR)
        return cal

    def _record_sync(self, db: Session, user_id: str, error: SyncErrorCode | None) -> None:
        source, now = EvidenceSource.CALENDAR.value, datetime.now(timezone.utc)
        row = integrations_repo.get_sync_state(db, user_id=user_id, source=source)
        if row is None:
            row = SyncState(user_id=user_id, source=source)
            integrations_repo.add_sync_state(db, row)
        row.last_attempt_at, row.last_error_code = now, error.value if error else None
        if error is None:
            row.last_success_at = now

    def _record_failure(self, db: Session, user_id: str, code: SyncErrorCode) -> None:
        """In its own transaction, after the failed import was rolled back."""
        try:
            self._record_sync(db, user_id, code)
            db.commit()
        except Exception as exc:  # the person still gets the answer about their import
            db.rollback()
            logger.error("sync state not saved: %s", type(exc).__name__)

    def _import_event(self, db: Session, actor: UserSummaryDTO, ev: Event) -> str:
        """Store or refresh one VEVENT; returns the CalendarImportOut counter it falls under."""
        email = actor.email.lower()
        # Everything read from the untrusted VEVENT stays inside this try: one bad event never aborts the file.
        try:
            cancelled = str(_first(ev.get("STATUS", ""))).upper() == "CANCELLED"
            start = ev.start
            if not isinstance(start, datetime):  # datetime subclasses date: check datetime first
                return "skipped_all_day"
            # ev.end silently returns start when both DTEND and DURATION are missing.
            if "DTEND" not in ev and ev.DURATION is None:
                return "skipped_no_end"
            end = ev.end
            uid = str(_first(ev.get("UID", ""))).strip()
            if not uid or not isinstance(end, datetime):
                return "skipped_invalid"
            start_utc, end_utc = _calendar_utc(start), _calendar_utc(end)
            day = business_date(start_utc)
            # ATTENDEE;VALUE=TEXT parses as vText, which iterates as characters: keep real addresses only.
            partstat = next(
                (
                    str(a.params.get("PARTSTAT", "NEEDS-ACTION")).upper()
                    for a in ev.attendees
                    if isinstance(a, vCalAddress) and a.email.lower() == email
                ),
                None,
            )
            # The organizer of a meeting they did not list themselves in is taken as attending.
            if partstat is None and str(getattr(ev.get("ORGANIZER"), "email", "")).lower() == email:
                partstat = "ACCEPTED"
            summary = _text(str(_first(ev.get("SUMMARY", ""))))
            text = f"{summary}\n{_first(ev.get('DESCRIPTION', ''))}"
        except (ValueError, ArithmeticError, AttributeError):
            # icalendar's InvalidCalendar / IncompleteComponent, a year-1 or year-9999 time overflowing on
            # conversion, or a property of an unexpected type.
            return "skipped_invalid"
        if end_utc < start_utc:
            return "skipped_invalid"

        uid_key = uid if len(uid) <= _UID_MAX else hashlib.sha256(uid.encode()).hexdigest()
        # shortcut: start is part of the key, so a rescheduled meeting becomes a new row and the old one stays;
        # match on UID alone (plus RECURRENCE-ID) if that shows up in timesheets.
        # shortcut: RRULE is not expanded; one row per VEVENT; expand with dateutil.rrule if demo calendars need recurring meetings.
        key = f"calendar:{actor.id}:{uid_key}:{start_utc.isoformat()}"
        row = integrations_repo.get_activity_by_external_id(db, external_event_id=key)
        # Unconfirmed = needs_project / ambiguous. matched may be the employee's own assignment
        # (assign_evidence sets the same value) and dismissed is their decision: re-import keeps their project.
        unconfirmed = row is not None and row.match_status in (MatchStatus.NEEDS_PROJECT.value, MatchStatus.AMBIGUOUS.value)

        if cancelled:
            skip = "skipped_cancelled"
        elif partstat is None:
            skip = "skipped_not_invited"
        elif partstat not in _KEPT_PARTSTATS:
            skip = "skipped_declined"  # DECLINED, or DELEGATED to someone else
        else:
            skip = None
        if skip:
            if row is None:
                return skip
            # Stored earlier (matched or not), now off for this employee: keep the row and its project but
            # mark it, so the suggestion builder (which ignores declined/cancelled meetings) stops counting it.
            return self._set_response(row, "cancelled" if cancelled else "declined")
        hits: dict[str, str] = {}
        for m in projects_contract.list_active_memberships(db, user_id=actor.id, on_date=day):
            p = projects_contract.get_project_summary(db, m.project_id)
            if p is not None and (_mentions(text, p.code) or _mentions(text, p.name)):
                hits[p.id] = p.code
        if len(hits) == 1:
            (project_id, resource_ref), match_status = next(iter(hits.items())), MatchStatus.MATCHED.value
        else:
            project_id, resource_ref = None, ""
            match_status = (MatchStatus.AMBIGUOUS if hits else MatchStatus.NEEDS_PROJECT).value

        fields = dict(
            ends_at=end_utc,
            response=partstat.lower(),
            detail=summary,
            project_id=project_id,
            resource_ref=resource_ref,
            match_status=match_status,
        )
        if row is not None:
            if not unconfirmed:
                # The employee's project choice stands; only the answer follows the calendar (a cancelled meeting is back on).
                return self._set_response(row, fields["response"])
            # SQLite hands ends_at back naive: compare in UTC, or every re-import would count as "updated".
            changed = {n: v for n, v in fields.items() if (_as_utc(row.ends_at) if n == "ends_at" else getattr(row, n)) != v}
            for name, value in changed.items():
                setattr(row, name, value)
            return "updated" if changed else "unchanged"
        integrations_repo.add_activity(
            db,
            ActivityLog(
                source=EvidenceSource.CALENDAR.value,
                external_event_id=key,
                event_type=EvidenceEventType.MEETING.value,
                external_actor=actor.email,
                occurred_at=start_utc,
                user_id=actor.id,
                **fields,
            ),
        )
        return "imported"

    def _set_response(self, row: ActivityLog, response: str) -> str:
        if row.response == response:
            return "unchanged"
        row.response = response
        return "updated"

    # ---------- Employee evidence ----------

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

    def list_my_evidence(self, db: Session, actor_user_id: str, week_start: date) -> list[EvidenceOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        _, start, end = _week_bounds(week_start)
        rows = integrations_repo.list_user_activity(db, user_id=actor.id, start=start, end=end)
        return [_evidence_out(r) for r in rows]

    def assign_evidence(
        self,
        db: Session,
        actor_user_id: str,
        activity_id: str,
        payload: EvidenceAssignRequest,
        ctx: RequestContext,
    ) -> EvidenceOut:
        actor = self._get_actor_summary(db, actor_user_id)
        row = integrations_repo.get_activity(db, activity_id)
        if row is None or row.user_id != actor.id:
            # Someone else's evidence looks exactly like missing evidence.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence not found.")
        old = {"old_project_id": row.project_id, "old_status": row.match_status}
        if payload.dismiss:
            row.project_id, row.match_status = None, MatchStatus.DISMISSED.value
        elif payload.internal:
            row.project_id, row.match_status = None, MatchStatus.INTERNAL.value
        else:
            day = business_date(row.occurred_at)
            if not projects_contract.is_member(db, user_id=actor.id, project_id=payload.project_id, on_date=day):
                self._deny(
                    db,
                    actor,
                    ctx,
                    f"You can only assign evidence to a project you were a member of on {day.isoformat()}.",
                    metadata={"activity_id": row.id, "project_id": payload.project_id},
                )
            if row.source in _SOURCE_RULES and payload.project_id in projects_contract.list_revoked_project_ids(
                db, user_id=actor.id, kind=_SOURCE_RULES[row.source][0], ref=row.resource_ref, at=_as_utc(row.occurred_at)
            ):
                self._deny(
                    db,
                    actor,
                    ctx,
                    f"Your access to {row.resource_ref} for this project had ended before this activity, so it cannot "
                    "be placed there. Choose another project or Internal, or ask the project manager.",
                    metadata={"activity_id": row.id, "project_id": payload.project_id},
                )
            row.project_id, row.match_status = payload.project_id, MatchStatus.MATCHED.value
        identity_contract.record_audit_log(  # never the title or the resource: they are private to the employee
            db,
            event_type="evidence.assigned",
            status="success",
            detail=f"Own {row.source} activity set to {row.match_status}",
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=actor.id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"activity_id": row.id, "source": row.source, "project_id": row.project_id,
                           "status": row.match_status, **old},
        )
        db.commit()
        db.refresh(row)
        return _evidence_out(row)

    def list_my_sources(self, db: Session, actor_user_id: str) -> list[SourceInfoOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        flags = identity_contract.get_privacy_flags(db, actor.id)
        out = []
        for source, (flag, fields, purpose) in _SOURCE_INFO.items():
            connectable = source in _SOURCE_RULES  # github / jira, named like the projects providers
            handle = projects_contract.get_linked_handle(db, user_id=actor.id, provider=source) if connectable else None
            enabled, can_connect = getattr(flags, flag), connectable and connect.is_available(source)
            # Before the first recorded import (and always for GitHub / Jira) the newest stored evidence tells.
            state = integrations_repo.get_sync_state(db, user_id=actor.id, source=source)
            last_import_at = (state and state.last_success_at) or integrations_repo.last_import_at(
                db, user_id=actor.id, source=source
            )
            error = SyncErrorCode(state.last_error_code) if state and state.last_error_code else None
            if not enabled:
                recovery = RecoveryAction.TURN_ON_COLLECTION
            elif connectable and handle is None:
                recovery = RecoveryAction.CONNECT_ACCOUNT if can_connect else RecoveryAction.ASK_IT_TO_LINK
            else:
                recovery = _IMPORT_FAILURES[error][2] if error else None
            out.append(SourceInfoOut(
                source=source,
                enabled=enabled,
                fields_collected=fields,
                purpose=purpose + _SOURCE_PURPOSE_NOTE,
                last_import_at=_as_utc(last_import_at),
                last_attempt_at=_as_utc(state.last_attempt_at) if state else None,
                last_error_code=error,
                recovery_action=recovery,
                has_demo_data=integrations_repo.has_demo_activity(db, user_id=actor.id, source=source),
                connect_available=can_connect,
                connected=handle is not None,
                handle=handle,
            ))
        return out

    # ---------- IT: events from unknown tool accounts (US17-07) ----------

    def list_unknown_account_counts(
        self, db: Session, actor_user_id: str, since: date | None, ctx: RequestContext
    ) -> list[DiscardedCountOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_it:
            self._deny(db, actor, ctx, "Only IT may view unknown tool account counts.")
        rows = integrations_repo.list_discarded(db, since=since or business_today() - timedelta(days=30))
        return [DiscardedCountOut(day=r.day, source=r.source, count=r.count) for r in rows]

    # ---------- Manager-safe presence ----------

    def evidence_presence(
        self, db: Session, actor_user_id: str, user_id: str, week_start: date, ctx: RequestContext
    ) -> EvidencePresenceOut:
        actor = self._get_actor_summary(db, actor_user_id)
        days, start, end = _week_bounds(week_start)
        denied = "Only Leadership, the sector Manager or a PM of this person's projects may view evidence presence."
        target = identity_contract.get_user_summary(db, user_id)
        if target is None:
            if actor.is_leadership:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
            # An unknown id must look exactly like someone you may not see.
            self._deny(db, actor, ctx, denied, target_user_id=user_id)

        project_ids = {
            m.project_id
            for d in days
            for m in projects_contract.list_active_memberships(db, user_id=target.id, on_date=d)
        }
        summaries = (projects_contract.get_project_summary(db, pid) for pid in sorted(project_ids))
        projects = [p for p in summaries if p is not None and _manages(actor, p)]
        if not projects and not (
            actor.is_leadership
            or (actor.is_sector_manager and actor.department_code == target.department_code)
        ):
            self._deny(db, actor, ctx, denied, target_user_id=target.id)

        seen = {
            (r.project_id, business_date(r.occurred_at))
            for r in integrations_repo.list_user_activity(db, user_id=target.id, start=start, end=end)
            # An assignee row is someone else's move on the person's issue, not their activity.
            if r.match_status == MatchStatus.MATCHED.value and r.role != "assignee"
        }
        return EvidencePresenceOut(
            user_id=target.id,
            week_start=week_start,
            projects=[
                ProjectPresenceOut(
                    project_id=p.id,
                    project_code=p.code,
                    days=[DayPresenceOut(day=d, has_evidence=(p.id, d) in seen) for d in days],
                )
                for p in projects
            ],
        )


integrations_service = IntegrationsService()


# ---------- In-app work as evidence (US35) ----------

# Audit event -> evidence title: the allow-list of in-app work. Titles are neutral (the audit detail holds emails).
# Not counted: sign-ins, password and privacy changes, refusals, the person's own timesheet edits and
# submission, and connecting their own tool account (sprint-1 finish-plan, US35).
APP_ACTIONS = {
    "account_request.onboarding_submitted": "Onboarding request submitted",
    "account_request.deactivation_submitted": "Deactivation request submitted",
    "account_request.reactivation_submitted": "Reactivation request submitted",
    "account_request.cancelled": "Account request cancelled",
    "account_request.rejected": "Account request rejected",
    "user.created": "Account created",
    "user.deactivated": "Account deactivated",
    "user.activated": "Account reactivated",
    "user.updated": "Account details updated",
    "user.unlocked": "Account unlocked",
    "user.sessions_force_revoked": "Sessions revoked",
    "external_identity.linked": "Tool account linked",
    "external_identity.corrected": "Tool account corrected",
    "access_request.created": "Access requested",
    "access_request.approved": "Access request approved",
    "access_request.rejected": "Access request rejected",
    "project.creation_requested": "Project requested",
    "project.approved": "Project confirmed",
    "project.rejected": "Project rejected",
    "project.cancelled": "Project request cancelled",
    "project.closed": "Project closed",
    "project.pm_reassigned": "Project manager changed",
    "project.member_added": "Project member added",
    "project.member_removed": "Project member removed",
    "project.resource_registered": "Project resource registered",
    "project.resource_retired": "Project resource retired",
    "timesheet.group_approved": "Timesheet approved",
    "timesheet.approved": "Timesheet approved",
    "timesheet.returned": "Timesheet returned",
    "timesheet.reopened": "Timesheet reopened",
}


def _on_audit_recorded(e: DomainEvent) -> None:
    """Copy an allow-listed successful action into the actor's evidence, inside the audit row's transaction."""
    p, db = e.payload, e.db
    actor_id = p["actor_user_id"]
    if p["status"] != "success" or not actor_id or p["event_type"] not in APP_ACTIONS:
        return
    try:
        if not identity_contract.get_privacy_flags(db, actor_id).timesheet_suggestions_enabled:
            return  # suggestions switched off: nothing to suggest from
        # Only a project the person manages; any other named project (or none) is Internal work.
        project = p["metadata"].get("project_id") and projects_contract.get_project_summary(db, p["metadata"]["project_id"])
        manages = bool(project) and project.project_manager_id == actor_id
        # Plain add, no savepoint: begin_nested() would flush the caller's half-finished work, and
        # app:<audit id> is a fresh uuid per audit row, so there is nothing to dedupe.
        db.add(ActivityLog(
            source=EvidenceSource.APP.value,
            external_event_id=f"app:{p['audit_id']}",
            event_type=EvidenceEventType.APP_ACTION.value,
            occurred_at=p["occurred_at"],
            detail=APP_ACTIONS[p["event_type"]],
            user_id=actor_id,
            project_id=project.id if manages else None,
            match_status=(MatchStatus.MATCHED if manages else MatchStatus.INTERNAL).value,
        ))
    except Exception:
        # Never raise: the bus would roll back the caller's still-open transaction (identity_repo.add_audit_log).
        logger.exception("app activity evidence failed", extra={"audit_id": p["audit_id"]})


# Module import runs once per process, so this never doubles up (never subscribe in create_app()).
event_bus.subscribe("identity.audit_recorded", _on_audit_recorded)
