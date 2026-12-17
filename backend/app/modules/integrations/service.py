import hashlib
import hmac
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.dates import BUSINESS_TZ, business_date
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.models import (
    ActivityLog,
    EvidenceEventType,
    EvidenceSource,
    MatchStatus,
)
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.schemas import (
    DayPresenceOut,
    EvidenceAssignRequest,
    EvidenceOut,
    EvidencePresenceOut,
    ProjectPresenceOut,
)
from app.modules.projects.contracts import ProjectSummaryDTO, projects_contract

_DETAIL_MAX = 1000
_STATUS_MAX = 100

# Jira sends X-Hub-Signature as "<method>=<hex>"; anything but sha256 is refused.
_JIRA_DIGESTS = {"sha256": hashlib.sha256}

# source -> (projects resource kind, privacy flag that must be on)
_SOURCE_RULES = {
    EvidenceSource.GITHUB.value: ("github_repo", "github_enabled"),
    EvidenceSource.JIRA.value: ("jira_project", "jira_enabled"),
}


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


def _parse_json(raw: bytes) -> dict:
    try:
        payload = json.loads(raw)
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
    item = (
        next((i for i in items if _dig(i, "field") == "status"), None)
        if isinstance(items, list)
        else None
    )
    issue_key, account_id, ts = _dig(p, "issue", "key"), _dig(p, "user", "accountId"), _dig(p, "timestamp")
    if item is None or not isinstance(issue_key, str) or not isinstance(account_id, str) or type(ts) is not int:
        return []
    # timestamp: epoch MILLISECONDS. Atlassian's webhook docs show "timestamp": 1606480436302
    # (13 digits = 2020-11-27T12:33:56Z). Confirm with the first real delivery.
    try:
        when = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return []
    # issue.fields.project.key is not in Atlassian's sample payload, so fall back to the key prefix.
    project_key = _dig(p, "issue", "fields", "project", "key")
    if not isinstance(project_key, str) or not project_key:
        project_key = issue_key.split("-", 1)[0]
    change_id = _dig(p, "changelog", "id")
    summary = _text(_dig(p, "issue", "fields", "summary"))
    return [
        _Event(
            external_event_id=f"jira:{issue_key}:{change_id if change_id is not None else ts}",
            event_type=EvidenceEventType.ISSUE_TRANSITION.value,
            handle=account_id,
            email=None,
            resource_ref=project_key.upper(),
            occurred_at=when,
            detail=_text(f"{issue_key} {summary}".strip()),
            status_from=_text(item.get("fromString"), _STATUS_MAX) or None,
            status_to=_text(item.get("toString"), _STATUS_MAX) or None,
        )
    ]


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
        source=EvidenceSource(row.source),
        event_type=EvidenceEventType(row.event_type),
        external_actor=row.external_actor,
        resource_ref=row.resource_ref,
        occurred_at=_as_utc(row.occurred_at),
        ends_at=_as_utc(row.ends_at),
        response=row.response,
        status_from=row.status_from,
        status_to=row.status_to,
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
                # The same commit arrives again when a branch is pushed elsewhere.
                if integrations_repo.activity_exists(db, external_event_id=ev.external_event_id):
                    continue
                day = business_date(ev.occurred_at)
                user_id = projects_contract.find_user_by_external_handle(
                    db, provider=source, handle=ev.handle, email=ev.email
                )
                if user_id is None:
                    integrations_repo.increment_discarded(db, day=day, source=source)
                    continue
                if not getattr(identity_contract.get_privacy_flags(db, user_id), flag):
                    continue  # access is not consent: discard without counting
                project_id, match_status = self._match(db, user_id=user_id, kind=kind, ref=ev.resource_ref, day=day)
                # Savepoint: a commit stored concurrently by another delivery skips only that commit.
                # shortcut: pysqlite's legacy mode commits a savepoint opened before the first write on
                # release; harmless (rows dedupe on external_event_id), and production runs Postgres.
                try:
                    with db.begin_nested():
                        integrations_repo.add_activity(
                            db,
                            ActivityLog(
                                source=source,
                                external_event_id=ev.external_event_id,
                                event_type=ev.event_type,
                                external_actor=ev.handle or ev.email or "",
                                resource_ref=ev.resource_ref,
                                occurred_at=ev.occurred_at,
                                status_from=ev.status_from,
                                status_to=ev.status_to,
                                detail=ev.detail,
                                user_id=user_id,
                                project_id=project_id,
                                match_status=match_status,
                            ),
                        )
                except IntegrityError:
                    if not integrations_repo.activity_exists(db, external_event_id=ev.external_event_id):
                        raise  # not a duplicate: outer handler answers 503 so the sender retries
                    continue
                stored += 1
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

    def _match(self, db: Session, *, user_id: str, kind: str, ref: str, day: date) -> tuple[str | None, str]:
        """Resource projects the person belonged to on that day: one = matched, none / several = employee picks."""
        resource_projects = {p.id for p in projects_contract.find_projects_for_resource(db, kind=kind, ref=ref)}
        # A person can hold several membership rows for one project: compare project ids.
        member_projects = {
            m.project_id for m in projects_contract.list_active_memberships(db, user_id=user_id, on_date=day)
        }
        candidates = resource_projects & member_projects
        if len(candidates) == 1:
            return next(iter(candidates)), MatchStatus.MATCHED.value
        return None, (MatchStatus.AMBIGUOUS if candidates else MatchStatus.NEEDS_PROJECT).value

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
        if payload.dismiss:
            row.project_id, row.match_status = None, MatchStatus.DISMISSED.value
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
            row.project_id, row.match_status = payload.project_id, MatchStatus.MATCHED.value
        db.commit()
        db.refresh(row)
        return _evidence_out(row)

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
            if r.match_status == MatchStatus.MATCHED.value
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
