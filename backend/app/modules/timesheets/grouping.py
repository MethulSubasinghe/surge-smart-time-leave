"""
Cross-referencing & Grouping Engine (`TimesheetService.groupLogsAndCalculateDuration()`).

Implements Surge's capacity-aware, overlap-free suggestion rules:
1. Priority 0 — Accepted/completed Surge calendar meetings claim their exact interval first.
2. Priority 1 — Jira "In Progress" windows (paired per issue key from status transitions,
   clipped to 09:00–17:00 business hours minus 12:00–12:30 lunch, and flagged `weak` if no
   supporting commits/PRs/worklogs/meetings occurred inside the window) and explicit Jira worklogs.
3. Priority 2 — Standalone GitHub/Jira/Surge Portal sessions outside any Jira window,
   clustered with a 2-hour max gap and a 30-minute lead-in before the first event,
   grouped into one daily entry per task (matching Jira issue key or shared content tokens)
   and flagged `estimate`.
4. Priority 3 — Tentative/unanswered calendar meetings (when response_status is present)
   flagged `did_you_attend`.

Overlapping time is counted once (earlier priority wins and marks truncated lines `overlap`),
every suggested entry is rounded to the nearest 0.25h, weekdays are capped at
`weekly_capacity_hours / 5` (floored to whole quarters), and weekends have a 0h cap.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.integrations.contracts import RawActivityLogDTO
from app.modules.projects.contracts import ProjectSummaryDTO
from app.modules.timesheets.models import EntrySource

try:
    BUSINESS_TZ = ZoneInfo("Asia/Colombo")
except Exception:  # pragma: no cover - fallback when tzdata is unavailable
    BUSINESS_TZ = timezone(timedelta(hours=5, minutes=30))

QUARTER = Decimal("0.25")
QUARTER_SECONDS = 15 * 60  # 0.25h in seconds
SESSION_GAP = timedelta(hours=2)
SESSION_LEAD = timedelta(minutes=30)
PORTAL_SESSION_LEAD = timedelta(minutes=15)
MAX_DAILY_HOURS = Decimal("10.0")
WORKING_HOURS: tuple[time, time] = (time(9, 0), time(17, 0))
LUNCH_BREAK: tuple[time, time] = (time(12, 0), time(12, 30))
IN_PROGRESS_STATUSES = {"in progress"}
STATUS_CHANGE_RE = re.compile(r"status\s*:\s*([^;]+?)\s*->\s*([^;]+)", re.IGNORECASE)

JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d+)\b")
PORTAL_KEY_RE = re.compile(r"^(HR|IT)-[A-Z0-9_]{2,32}$")
WORD_RE = re.compile(r"[a-z0-9]{3,}")
STOP_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "into",
    "that",
    "this",
    "fix",
    "feat",
    "chore",
    "update",
    "add",
    "remove",
    "merge",
    "pull",
    "request",
    "branch",
    "commit",
    "main",
    "master",
    "wip",
    "surge",
}

Interval = tuple[datetime, datetime]


def business_today() -> date:
    """Current calendar date in Surge's business timezone (Asia/Colombo)."""
    return datetime.now(BUSINESS_TZ).date()


def to_business_tz(dt: datetime) -> datetime:
    """Convert aware or naive (assumed UTC) datetime to Surge's business timezone."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BUSINESS_TZ)


def weekly_cap_quarters(weekly_capacity_hours: float | Decimal) -> int:
    """Weekly contracted capacity cap in whole 0.25h quarters."""
    return max(0, int(Decimal(str(weekly_capacity_hours)) * 4))


def weekly_cap_hours(weekly_capacity_hours: float | Decimal) -> Decimal:
    """Weekly contracted capacity cap in hours (0.25h steps)."""
    return Decimal(weekly_cap_quarters(weekly_capacity_hours)) / Decimal(4)


def day_cap_quarters(weekly_capacity_hours: float | Decimal, day: date) -> int:
    """Flexible daily cap in whole 0.25h quarters (up to 10h/day, bounded by weekly capacity)."""
    _ = day
    return min(int(MAX_DAILY_HOURS * 4), weekly_cap_quarters(weekly_capacity_hours))


def day_cap_hours(weekly_capacity_hours: float | Decimal, day: date) -> Decimal:
    """Flexible daily cap in hours (up to 10h/day, bounded by weekly capacity)."""
    return Decimal(day_cap_quarters(weekly_capacity_hours, day)) / Decimal(4)


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=BUSINESS_TZ)


def _merge_intervals(intervals: list[Interval]) -> list[Interval]:
    cleaned = sorted(((s, e) for s, e in intervals if s < e), key=lambda pair: pair[0])
    if not cleaned:
        return []
    merged: list[Interval] = [cleaned[0]]
    for s, e in cleaned[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(pieces: list[Interval], cuts: list[Interval]) -> list[Interval]:
    remaining = _merge_intervals(pieces)
    for cs, ce in _merge_intervals(cuts):
        next_remaining: list[Interval] = []
        for s, e in remaining:
            if ce <= s or cs >= e:
                next_remaining.append((s, e))
            else:
                if s < cs:
                    next_remaining.append((s, cs))
                if ce < e:
                    next_remaining.append((ce, e))
        remaining = next_remaining
    return remaining


def _total_seconds(pieces: list[Interval]) -> int:
    return int(sum((e - s).total_seconds() for s, e in pieces if e > s))


def _log_role(log: RawActivityLogDTO) -> str:
    """Jira changelog role: 'both' (own move on own issue), 'assignee' (other's move on own issue), 'actor' (own move on other's issue), or ''."""
    return str((log.metadata or {}).get("role") or "").strip().lower()


def _in_progress(status_name: str | None) -> bool:
    return (status_name or "").strip().casefold() in IN_PROGRESS_STATUSES


def _extract_status_transition(log: RawActivityLogDTO) -> tuple[str, str] | None:
    if log.provider != "jira":
        return None
    meta = log.metadata or {}

    if meta.get("status_from") is not None or meta.get("status_to") is not None:
        return str(meta.get("status_from") or "").strip(), str(meta.get("status_to") or "").strip()

    changes = meta.get("changes")
    if isinstance(changes, list):
        for item in changes:
            if isinstance(item, dict) and str(item.get("field") or "").strip().lower() == "status":
                return str(item.get("from") or "").strip(), str(item.get("to") or "").strip()

    change_str = str(meta.get("change") or "")
    match = STATUS_CHANGE_RE.search(change_str)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return None


@dataclass(frozen=True)
class SuggestedEntryDTO:
    entry_date: date
    project_id: str | None
    task_key: str
    title: str
    notes: str
    hours: float
    source: EntrySource
    fingerprint: str
    evidence: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _WorkCluster:
    entry_date: date
    project_id: str | None
    task_key: str
    primary_title: str
    logs: list[RawActivityLogDTO] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)

    @property
    def min_time(self) -> datetime:
        return min(to_business_tz(log.started_at) for log in self.logs)

    @property
    def max_time(self) -> datetime:
        return max(to_business_tz(log.ended_at or log.started_at) for log in self.logs)

    def interval(self) -> Interval:
        lead = (
            PORTAL_SESSION_LEAD
            if any(l.provider == "surge_portal" for l in self.logs)
            else SESSION_LEAD
        )
        day_start = _at(self.entry_date, time.min)
        day_end = _at(self.entry_date + timedelta(days=1), time.min)
        start = max(day_start, self.min_time - lead)
        end = min(day_end, self.max_time)
        if end <= start:
            end = min(day_end, start + lead)
        return (start, end)


@dataclass
class _DailyTask:
    entry_date: date
    project_id: str | None
    task_key: str
    primary_title: str
    has_jira_title: bool = False
    sessions: list[_WorkCluster] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)


@dataclass
class _Candidate:
    entry_date: date
    priority: int  # 0=accepted meeting, 1=jira window/worklog, 2=standalone session, 3=tentative meeting
    sort_start: datetime
    project_id: str | None
    task_key: str
    title: str
    base_notes: str
    source: EntrySource
    fingerprint: str
    pieces: list[Interval]
    flags: tuple[str, ...]
    evidence: list[dict[str, Any]]


def _extract_issue_key(log: RawActivityLogDTO) -> str:
    meta = log.metadata or {}
    meta_key = str(meta.get("issue_key") or "").strip().upper()
    if meta_key and (JIRA_KEY_RE.fullmatch(meta_key) or PORTAL_KEY_RE.fullmatch(meta_key)):
        return meta_key
    match = JIRA_KEY_RE.search(log.title.upper())
    if match:
        return match.group(1)
    for field_name in ("branch", "commit_message", "description"):
        val = str(meta.get(field_name) or "")
        if val:
            m = JIRA_KEY_RE.search(val.upper())
            if m:
                return m.group(1)
    return ""


def _tokenize(text: str, extra_ignore: set[str] | None = None) -> set[str]:
    ignore = STOP_WORDS | (extra_ignore or set())
    return {w for w in WORD_RE.findall(text.lower()) if w not in ignore}


def _resolve_project_for_log(
    log: RawActivityLogDTO,
    projects: list[ProjectSummaryDTO],
) -> ProjectSummaryDTO | None:
    if not projects:
        return None

    by_code = {p.code.strip().upper(): p for p in projects}
    by_repo = {p.github_repo.strip().lower(): p for p in projects if p.github_repo.strip()}
    by_repo_short = {
        p.github_repo.strip().split("/")[-1].lower(): p
        for p in projects
        if p.github_repo.strip()
    }

    hint = (log.project_hint or "").strip()
    if log.provider == "jira":
        if hint.upper() in by_code:
            return by_code[hint.upper()]
        key = _extract_issue_key(log)
        if key and key.split("-")[0] in by_code:
            return by_code[key.split("-")[0]]

    if log.provider == "github":
        if hint.lower() in by_repo:
            return by_repo[hint.lower()]
        short = hint.split("/")[-1].lower() if hint else ""
        if short in by_repo_short:
            return by_repo_short[short]
        key = _extract_issue_key(log)
        if key and key.split("-")[0] in by_code:
            return by_code[key.split("-")[0]]

    if log.provider == "google_calendar":
        lower_title = log.title.lower()
        key = _extract_issue_key(log)
        if key and key.split("-")[0] in by_code:
            return by_code[key.split("-")[0]]
        for p in projects:
            if len(p.name.strip()) >= 3 and re.search(rf"\b{re.escape(p.name.strip().lower())}\b", lower_title):
                return p
            if len(p.code.strip()) >= 2 and re.search(rf"\b{re.escape(p.code.strip().lower())}\b", lower_title):
                return p

    return None


def _clean_jira_title(title: str, issue_key: str) -> str:
    cleaned = title.strip()
    if issue_key:
        cleaned = re.sub(
            rf"^\[?{re.escape(issue_key)}\]?\s*[-:]?\s*", "", cleaned, flags=re.IGNORECASE
        ).strip()
        if re.search(rf"\b{re.escape(issue_key)}\b", cleaned, flags=re.IGNORECASE):
            return cleaned
        return f"{issue_key}: {cleaned}" if cleaned else issue_key
    return cleaned


def _format_evidence(
    logs: list[RawActivityLogDTO],
    *,
    session_index: int = 1,
    session_count: int = 1,
    session_started_at: datetime | None = None,
    session_ended_at: datetime | None = None,
    session_duration_seconds: int | None = None,
    flags: list[str] | None = None,
) -> list[dict[str, Any]]:
    ordered = sorted(logs, key=lambda l: to_business_tz(l.started_at))
    s_start = session_started_at or (ordered[0].started_at if ordered else None)
    s_end = session_ended_at or (
        max((l.ended_at or l.started_at) for l in ordered) if ordered else None
    )
    s_secs = (
        session_duration_seconds
        if session_duration_seconds is not None
        else (int(max(0.0, (s_end - s_start).total_seconds())) if s_start and s_end else 0)
    )
    items: list[dict[str, Any]] = []
    for l in ordered:
        meta = dict(l.metadata or {})
        item: dict[str, Any] = {
            "external_id": l.external_id,
            "provider": l.provider,
            "title": l.title[:200],
            "project_hint": l.project_hint,
            "started_at": l.started_at.isoformat(),
            "ended_at": l.ended_at.isoformat() if l.ended_at else None,
            "duration_minutes": l.duration_minutes,
            "url": l.url,
            "kind": str(meta.get("kind") or ""),
            "detail": str(meta.get("detail") or meta.get("change") or ""),
            "metadata": meta,
            "session_index": session_index,
            "session_count": session_count,
            "session_started_at": s_start.isoformat() if s_start else None,
            "session_ended_at": s_end.isoformat() if s_end else None,
            "session_duration_seconds": s_secs,
        }
        if flags:
            item["flags"] = list(flags)
        items.append(item)
    return items


def _cluster_source(logs: list[RawActivityLogDTO]) -> EntrySource:
    providers = {l.provider for l in logs}
    if "jira" in providers and "github" in providers:
        return EntrySource.JIRA_GITHUB
    if "jira" in providers:
        return EntrySource.JIRA
    if "github" in providers:
        return EntrySource.GITHUB
    if "surge_portal" in providers:
        return EntrySource.SURGE_PORTAL
    if "google_calendar" in providers:
        return EntrySource.GOOGLE_CALENDAR
    return EntrySource.MANUAL


def _format_notes_with_flags(base_notes: str, flags: list[str]) -> str:
    flag_labels = {
        "overlap": "overlap trimmed",
        "weak": "weak — verify activity",
        "estimate": "estimated session",
        "did_you_attend": "did you attend?",
    }
    tags = [flag_labels.get(f, f) for f in flags]
    if not tags:
        return base_notes
    suffix = f"[{', '.join(tags)}]"
    return f"{base_notes} · {suffix}" if base_notes else suffix


def _in_date_range(d: date, week_start: date | None, week_end: date | None) -> bool:
    if week_start is not None and d < week_start:
        return False
    if week_end is not None and d > week_end:
        return False
    return True


def group_logs_and_calculate_duration(
    raw_logs: list[RawActivityLogDTO],
    projects: list[ProjectSummaryDTO],
    *,
    week_start: date | None = None,
    week_end: date | None = None,
    weekly_capacity_hours: float | Decimal = 40.0,
    now: datetime | None = None,
    reserved_hours_by_day: dict[date, Decimal] | None = None,
) -> list[SuggestedEntryDTO]:
    """
    Turns raw worktool logs into capacity-capped, non-overlapping quarter-hour suggestions:
    - Priority 0: Accepted/completed Surge calendar meetings
    - Priority 1: Jira "In Progress" windows (clipped to 09:00–17:00 minus 12:00–12:30 lunch)
                  and explicit Jira worklogs
    - Priority 2: Standalone GitHub/Jira/Surge Portal sessions (2h gap, 30m lead-in)
    - Priority 3: Tentative/unanswered calendar meetings (`did_you_attend`)
    - Weekdays capped at `weekly_capacity_hours / 5` (whole 0.25h quarters); weekends cap 0h.
    """
    project_by_id = {p.id: p for p in projects}
    resolved_project: dict[int, ProjectSummaryDTO | None] = {
        id(log): _resolve_project_for_log(log, projects) for log in raw_logs
    }

    if now is not None:
        effective_now = to_business_tz(now)
    elif week_end is not None:
        # Close open Jira windows at end of Friday (or week_end if weekday)
        close_day = week_end
        while close_day.weekday() >= 5 and (week_start is None or close_day > week_start):
            close_day -= timedelta(days=1)
        effective_now = _at(close_day, WORKING_HOURS[1])
    else:
        effective_now = datetime.now(BUSINESS_TZ)

    candidates: list[_Candidate] = []

    # Separate calendar events, Jira status transitions, Jira worklogs, and point work logs
    calendar_logs: list[RawActivityLogDTO] = []
    jira_worklogs: list[RawActivityLogDTO] = []
    jira_status_logs: list[tuple[RawActivityLogDTO, str, str]] = []
    other_work_logs: list[RawActivityLogDTO] = []
    supporting_activity: list[tuple[RawActivityLogDTO, str | None, str]] = []

    for log in sorted(raw_logs, key=lambda l: to_business_tz(l.started_at)):
        proj = resolved_project[id(log)]
        proj_id = proj.id if proj else None
        issue_key = _extract_issue_key(log)
        meta = log.metadata or {}
        kind = str(meta.get("kind") or "").lower()

        if log.provider == "google_calendar":
            response = str(meta.get("response_status") or "").strip().casefold()
            if response in ("declined", "cancelled"):
                continue
            calendar_logs.append(log)
            if response not in ("tentative", "needsaction"):
                supporting_activity.append((log, proj_id, issue_key))
            continue

        if log.provider == "jira" and kind == "worklog" and (log.duration_minutes or 0) > 0:
            jira_worklogs.append(log)
            supporting_activity.append((log, proj_id, issue_key))
            continue

        transition = _extract_status_transition(log)
        if transition is not None:
            jira_status_logs.append((log, transition[0], transition[1]))
            continue

        other_work_logs.append(log)
        if log.provider == "github":
            supporting_activity.append((log, proj_id, issue_key))

    # ---- 1. Calendar Events (Priority 0 accepted, Priority 3 tentative/unanswered) ----
    for ev in calendar_logs:
        s_local = to_business_tz(ev.started_at)
        e_local = (
            to_business_tz(ev.ended_at)
            if ev.ended_at is not None
            else s_local + timedelta(minutes=max(1, ev.duration_minutes or 15))
        )
        if e_local <= s_local:
            continue
        ev_day = s_local.date()
        if not _in_date_range(ev_day, week_start, week_end):
            continue

        proj = resolved_project[id(ev)]
        meta = ev.metadata or {}
        response = str(meta.get("response_status") or "").strip().casefold()
        needs_confirmation = response in ("tentative", "needsaction")
        flags = ("did_you_attend",) if needs_confirmation else ()

        candidates.append(
            _Candidate(
                entry_date=ev_day,
                priority=3 if needs_confirmation else 0,
                sort_start=s_local,
                project_id=proj.id if proj else None,
                task_key=_extract_issue_key(ev),
                title=ev.title[:220],
                base_notes="Completed Surge Calendar event",
                source=EntrySource.GOOGLE_CALENDAR,
                fingerprint=f"cal:{ev.external_id}"[:200],
                pieces=[(s_local, e_local)],
                flags=flags,
                evidence=_format_evidence(
                    [ev],
                    session_started_at=s_local,
                    session_ended_at=e_local,
                    session_duration_seconds=int((e_local - s_local).total_seconds()),
                ),
            )
        )

    # ---- 2. Jira "In Progress" Windows (Priority 1) ----
    # Raw (start, end, project_id, issue_key) blocks so same-project/issue GitHub points inside aren't double-counted.
    jira_blocks: list[tuple[datetime, datetime, str | None, str]] = []
    transitions_by_key: dict[str, list[tuple[RawActivityLogDTO, str, str]]] = {}
    for entry in jira_status_logs:
        log, _from_s, _to_s = entry
        key = _extract_issue_key(log)
        if key:
            transitions_by_key.setdefault(key, []).append(entry)
        else:
            other_work_logs.append(log)

    for issue_key, seq in transitions_by_key.items():
        seq.sort(key=lambda item: to_business_tz(item[0].started_at))
        # Separate owner transitions (role in {"", "both", "assignee"}) from moves on others' issues (role == "actor")
        owner_seq = [item for item in seq if _log_role(item[0]) != "actor"]
        for log, _from_s, _to_s in seq:
            if _log_role(log) == "actor":
                # Moving someone else's issue (e.g. code review / QA hand-off) is a point activity, not a multi-day window
                other_work_logs.append(log)

        for idx, (log, from_s, to_s) in enumerate(owner_seq):
            role = _log_role(log)
            if _in_progress(to_s):
                proj = resolved_project[id(log)]
                proj_id = proj.id if proj else None
                win_start = to_business_tz(log.started_at)
                next_entry = owner_seq[idx + 1] if idx + 1 < len(owner_seq) else None
                closer_log = next_entry[0] if next_entry is not None else None
                win_end = to_business_tz(closer_log.started_at) if closer_log is not None else effective_now
                if win_end <= win_start:
                    continue

                jira_blocks.append((win_start, win_end, proj_id, issue_key))
                proj_code = project_by_id[proj_id].code if proj_id in project_by_id else "internal"
                title = _clean_jira_title(log.title, issue_key)[:220]

                cur_day = win_start.date()
                last_day = win_end.date()
                if week_start is not None and cur_day < week_start:
                    cur_day = week_start
                if week_end is not None and last_day > week_end:
                    last_day = week_end

                while cur_day <= last_day:
                    # Open Jira windows only fill business weekdays (Mon-Fri) so weekend days aren't fabricated
                    if cur_day.weekday() < 5:
                        lo = max(win_start, _at(cur_day, WORKING_HOURS[0]))
                        hi = min(win_end, _at(cur_day, WORKING_HOURS[1]))
                        pieces = _subtract_intervals(
                            [(lo, hi)], [(_at(cur_day, LUNCH_BREAK[0]), _at(cur_day, LUNCH_BREAK[1]))]
                        )
                        if pieces:
                            inside_logs: list[RawActivityLogDTO] = []
                            for act_log, act_proj_id, act_key in supporting_activity:
                                act_time = to_business_tz(act_log.started_at)
                                if not (lo <= act_time < hi):
                                    continue
                                if (act_key and act_key == issue_key) or (
                                    proj_id is not None and act_proj_id == proj_id
                                ):
                                    inside_logs.append(act_log)

                            ev_logs = [log]
                            if closer_log is not None:
                                ev_logs.append(closer_log)
                            ev_logs.extend(inside_logs)

                            has_support = len(inside_logs) > 0
                            flags = () if has_support else ("weak",)
                            src = (
                                EntrySource.JIRA_GITHUB
                                if any(l.provider == "github" for l in inside_logs)
                                else EntrySource.JIRA
                            )
                            gh_count = sum(1 for l in inside_logs if l.provider == "github")
                            base_note = (
                                f"Jira In Progress window + {gh_count} GitHub log(s)"
                                if gh_count
                                else "Jira In Progress window"
                            )
                            candidates.append(
                                _Candidate(
                                    entry_date=cur_day,
                                    priority=1,
                                    sort_start=lo,
                                    project_id=proj_id,
                                    task_key=issue_key,
                                    title=title,
                                    base_notes=base_note,
                                    source=src,
                                    fingerprint=f"jira-win:{proj_code}:{cur_day.isoformat()}:{issue_key}"[:200],
                                    pieces=pieces,
                                    flags=flags,
                                    evidence=_format_evidence(
                                        ev_logs,
                                        session_started_at=lo,
                                        session_ended_at=hi,
                                        session_duration_seconds=_total_seconds(pieces),
                                    ),
                                )
                            )
                    cur_day += timedelta(days=1)
            elif not _in_progress(from_s) and role != "assignee":
                # Own non-In-Progress transition (e.g. Review -> Done) acts as a point activity;
                # someone else's move on our issue (role == "assignee") is never a standalone point.
                other_work_logs.append(log)
            # Transitions closing "In Progress" are closers only and never standalone points.

    # ---- 3. Explicit Jira Worklogs (Priority 1) ----
    for wl in jira_worklogs:
        s_local = to_business_tz(wl.started_at)
        e_local = (
            to_business_tz(wl.ended_at)
            if wl.ended_at is not None and to_business_tz(wl.ended_at) > s_local
            else s_local + timedelta(minutes=int(wl.duration_minutes or 15))
        )
        wl_day = s_local.date()
        if not _in_date_range(wl_day, week_start, week_end):
            continue
        proj = resolved_project[id(wl)]
        proj_id = proj.id if proj else None
        issue_key = _extract_issue_key(wl)
        title = _clean_jira_title(wl.title, issue_key)[:220]
        candidates.append(
            _Candidate(
                entry_date=wl_day,
                priority=1,
                sort_start=s_local,
                project_id=proj_id,
                task_key=issue_key,
                title=title,
                base_notes="Jira worklog",
                source=EntrySource.JIRA,
                fingerprint=f"jira-wl:{wl.external_id}"[:200],
                pieces=[(s_local, e_local)],
                flags=(),
                evidence=_format_evidence(
                    [wl],
                    session_started_at=s_local,
                    session_ended_at=e_local,
                    session_duration_seconds=int((e_local - s_local).total_seconds()),
                ),
            )
        )

    # ---- 4. Standalone Point Sessions (Priority 2: 2h Gap + 30m Lead-In) ----
    clusters: list[_WorkCluster] = []
    ordered_work = sorted(other_work_logs, key=lambda l: to_business_tz(l.started_at))

    for log in ordered_work:
        log_local = to_business_tz(log.started_at)
        log_day = log_local.date()
        if not _in_date_range(log_day, week_start, week_end):
            continue

        proj = resolved_project[id(log)]
        proj_id = proj.id if proj else None
        issue_key = _extract_issue_key(log)

        # Points already inside a Jira "In Progress" block for the same project/issue add no duplicate time.
        if log.provider in ("github", "jira") and any(
            b_start <= log_local < b_end
            and (
                (issue_key and b_key == issue_key)
                or (proj_id is not None and b_proj_id == proj_id)
            )
            for b_start, b_end, b_proj_id, b_key in jira_blocks
        ):
            continue

        repo_ignore: set[str] = set()
        if proj is not None:
            repo_ignore.add(proj.code.lower())
            if proj.github_repo:
                repo_ignore.add(proj.github_repo.split("/")[-1].lower())
        token_text = " ".join(
            part
            for part in (
                log.title,
                str((log.metadata or {}).get("branch") or ""),
                str((log.metadata or {}).get("commit_message") or "")[:300],
            )
            if part
        )
        log_tokens = _tokenize(token_text, repo_ignore)

        is_portal_log = log.provider == "surge_portal"
        eligible: list[_WorkCluster] = []
        for c in clusters:
            if c.entry_date != log_day or c.project_id != proj_id:
                continue
            c_is_portal = any(l.provider == "surge_portal" for l in c.logs)
            if is_portal_log != c_is_portal:
                continue
            if issue_key and c.task_key and c.task_key != issue_key:
                continue
            gap = log_local - c.max_time
            if gap < SESSION_GAP:
                eligible.append(c)

        target_cluster: _WorkCluster | None = None
        if issue_key and eligible:
            key_matches = [c for c in eligible if c.task_key == issue_key]
            if key_matches:
                target_cluster = max(key_matches, key=lambda c: c.max_time)

        if target_cluster is None and log_tokens and eligible:
            best_overlap = 0
            for c in eligible:
                overlap = len(log_tokens & c.tokens)
                if overlap >= 2 and overlap > best_overlap:
                    best_overlap = overlap
                    target_cluster = c

        if target_cluster is None and eligible:
            target_cluster = max(eligible, key=lambda c: c.max_time)

        if target_cluster is not None:
            target_cluster.logs.append(log)
            target_cluster.tokens |= log_tokens
            if issue_key and not target_cluster.task_key:
                target_cluster.task_key = issue_key
            if log.provider == "jira":
                target_cluster.primary_title = _clean_jira_title(log.title, target_cluster.task_key)
        else:
            if log.provider == "surge_portal":
                title = str((log.metadata or {}).get("workflow_title") or log.title).strip()
            else:
                title = (
                    _clean_jira_title(log.title, issue_key)
                    if log.provider == "jira" or issue_key
                    else log.title.strip()
                )
            clusters.append(
                _WorkCluster(
                    entry_date=log_day,
                    project_id=proj_id,
                    task_key=issue_key,
                    primary_title=title[:220],
                    logs=[log],
                    tokens=set(log_tokens),
                )
            )

    # Combine standalone sessions for the same task on the same day into one candidate
    daily_tasks: list[_DailyTask] = []
    for session in clusters:
        session_has_jira = any(l.provider == "jira" for l in session.logs)
        session_is_portal = any(l.provider == "surge_portal" for l in session.logs)
        matched_task: _DailyTask | None = None

        if session.task_key:
            matched_task = next(
                (
                    t
                    for t in daily_tasks
                    if t.entry_date == session.entry_date
                    and t.project_id == session.project_id
                    and t.task_key == session.task_key
                ),
                None,
            )

        if matched_task is None and session.tokens:
            best_overlap = 0
            for t in daily_tasks:
                if t.entry_date != session.entry_date or t.project_id != session.project_id:
                    continue
                t_is_portal = any(l.provider == "surge_portal" for s in t.sessions for l in s.logs)
                if session_is_portal != t_is_portal:
                    continue
                if session.task_key and t.task_key and t.task_key != session.task_key:
                    continue
                overlap = len(session.tokens & t.tokens)
                if overlap >= 2 and overlap > best_overlap:
                    best_overlap = overlap
                    matched_task = t

        if matched_task is not None:
            matched_task.sessions.append(session)
            matched_task.tokens |= session.tokens
            if session.task_key and not matched_task.task_key:
                matched_task.task_key = session.task_key
            if session_has_jira and not matched_task.has_jira_title:
                matched_task.primary_title = session.primary_title
                matched_task.has_jira_title = True
        else:
            daily_tasks.append(
                _DailyTask(
                    entry_date=session.entry_date,
                    project_id=session.project_id,
                    task_key=session.task_key,
                    primary_title=session.primary_title,
                    has_jira_title=session_has_jira,
                    sessions=[session],
                    tokens=set(session.tokens),
                )
            )

    for task in daily_tasks:
        ordered_sessions = sorted(task.sessions, key=lambda s: s.min_time)
        all_logs = [l for s in ordered_sessions for l in s.logs]
        src = _cluster_source(all_logs)
        pieces = _merge_intervals([s.interval() for s in ordered_sessions])
        if not pieces:
            continue

        jira_count = sum(1 for l in all_logs if l.provider == "jira")
        gh_count = sum(1 for l in all_logs if l.provider == "github")
        portal_count = sum(1 for l in all_logs if l.provider == "surge_portal")
        summary_parts = []
        if jira_count:
            summary_parts.append(f"{jira_count} Jira log(s)")
        if gh_count:
            summary_parts.append(f"{gh_count} GitHub log(s)")
        if portal_count:
            summary_parts.append(f"{portal_count} Surge Portal log(s)")

        session_count = len(ordered_sessions)
        session_prefix = f"{session_count} work sessions · " if session_count > 1 else ""
        base_notes = (
            f"{session_prefix}Grouped from {' + '.join(summary_parts)}"
            if summary_parts
            else session_prefix.rstrip(" ·")
        )

        evidence: list[dict[str, Any]] = []
        for s_idx, sess in enumerate(ordered_sessions, start=1):
            iv_start, iv_end = sess.interval()
            evidence.extend(
                _format_evidence(
                    sess.logs,
                    session_index=s_idx,
                    session_count=session_count,
                    session_started_at=iv_start,
                    session_ended_at=iv_end,
                    session_duration_seconds=int((iv_end - iv_start).total_seconds()),
                )
            )

        proj_code = project_by_id[task.project_id].code if task.project_id in project_by_id else "internal"
        if task.task_key:
            fingerprint = f"task:{proj_code}:{task.entry_date.isoformat()}:{task.task_key}"
        else:
            first_start = ordered_sessions[0].min_time.strftime("%H%M%S")
            fingerprint = f"task:{proj_code}:{task.entry_date.isoformat()}:session-{first_start}"

        candidates.append(
            _Candidate(
                entry_date=task.entry_date,
                priority=2,
                sort_start=pieces[0][0],
                project_id=task.project_id,
                task_key=task.task_key,
                title=task.primary_title[:220],
                base_notes=base_notes,
                source=src,
                fingerprint=fingerprint[:200],
                pieces=pieces,
                flags=("estimate",),
                evidence=evidence,
            )
        )

    # ---- 5. Per-Day Overlap Deduction, Quarter-Hour Rounding, and Flexible Daily + Weekly Capacity Cap ----
    by_day: dict[date, list[_Candidate]] = {}
    for cand in candidates:
        by_day.setdefault(cand.entry_date, []).append(cand)

    suggestions: list[SuggestedEntryDTO] = []
    reserved = reserved_hours_by_day or {}
    total_reserved_q = sum(
        max(0, int((Decimal(str(h)) * 4).to_integral_value()))
        for h in reserved.values()
    )
    week_left_q = max(0, weekly_cap_quarters(weekly_capacity_hours) - total_reserved_q)

    for day in sorted(by_day.keys()):
        if week_left_q <= 0:
            break

        cap_q = day_cap_quarters(weekly_capacity_hours, day)
        if cap_q <= 0:
            continue

        reserved_hrs = reserved.get(day, Decimal(0))
        reserved_q = max(0, int((Decimal(str(reserved_hrs)) * 4).to_integral_value()))
        day_left_q = max(0, cap_q - reserved_q)
        if day_left_q <= 0:
            continue

        taken: list[Interval] = []
        day_candidates = sorted(by_day[day], key=lambda c: (c.priority, c.sort_start))
        for cand in day_candidates:
            if day_left_q <= 0 or week_left_q <= 0:
                break

            free = _subtract_intervals(cand.pieces, taken)
            taken = _merge_intervals(taken + free)
            raw_secs = _total_seconds(cand.pieces)
            free_secs = _total_seconds(free)

            flags = list(cand.flags)
            if free_secs < raw_secs and "overlap" not in flags:
                flags.append("overlap")

            quarters = min(
                (free_secs + QUARTER_SECONDS // 2) // QUARTER_SECONDS,
                day_left_q,
                week_left_q,
            )
            if quarters <= 0:
                continue

            day_left_q -= quarters
            week_left_q -= quarters
            hours = float(Decimal(quarters) / Decimal(4))

            ev_with_flags = [
                {**item, "flags": list(flags)} if flags else item for item in cand.evidence
            ]
            suggestions.append(
                SuggestedEntryDTO(
                    entry_date=cand.entry_date,
                    project_id=cand.project_id,
                    task_key=cand.task_key,
                    title=cand.title,
                    notes=_format_notes_with_flags(cand.base_notes, flags),
                    hours=hours,
                    source=cand.source,
                    fingerprint=cand.fingerprint,
                    evidence=ev_with_flags,
                )
            )

    suggestions.sort(key=lambda s: (s.entry_date, s.project_id or "~", s.title.lower()))
    return suggestions
