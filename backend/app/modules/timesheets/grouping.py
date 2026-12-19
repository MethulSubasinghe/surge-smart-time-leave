"""
Cross-referencing & Grouping Engine (`TimesheetService.groupLogsAndCalculateDuration()`).

Two-stage grouping for accurate, clean daily timesheets:
1. Chronological 4-minute work sessions: consecutive Jira & GitHub logs within
   MAX_LOG_INTERVAL_SECONDS (4 minutes) form a continuous work session; any gap > 4 minutes
   starts a new session so idle breaks are never counted as worked time.
2. Single daily entry per task: sessions belonging to the same task on the same project
   and day (matching Jira issue key or shared content tokens) are combined into ONE
   timesheet entry whose total duration is the sum of its active sessions, while each
   session boundary remains preserved in `evidence_json` for inspection.
Completed Surge Google Calendar events are added with exact duration.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.modules.integrations.contracts import RawActivityLogDTO
from app.modules.projects.contracts import ProjectSummaryDTO
from app.modules.timesheets.models import EntrySource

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

MAX_LOG_INTERVAL_SECONDS = 4 * 60  # 4 minutes max interval between consecutive logs in a task session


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
        return min(log.started_at for log in self.logs)

    @property
    def max_time(self) -> datetime:
        return max((log.ended_at or log.started_at) for log in self.logs)


@dataclass
class _DailyTask:
    entry_date: date
    project_id: str | None
    task_key: str
    primary_title: str
    has_jira_title: bool = False
    sessions: list[_WorkCluster] = field(default_factory=list)
    tokens: set[str] = field(default_factory=set)


def _extract_issue_key(log: RawActivityLogDTO) -> str:
    meta = log.metadata or {}
    meta_key = str(meta.get("issue_key") or "").strip().upper()
    if meta_key and (JIRA_KEY_RE.fullmatch(meta_key) or PORTAL_KEY_RE.fullmatch(meta_key)):
        return meta_key
    match = JIRA_KEY_RE.search(log.title.upper())
    if match:
        return match.group(1)
    # Also detect Jira issue keys from GitHub branch names or full commit messages/PR descriptions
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


def _round_hours(hours: float) -> float:
    return round(hours, 2)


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
        # 1. Explicit repo match
        if hint.lower() in by_repo:
            return by_repo[hint.lower()]
        short = hint.split("/")[-1].lower() if hint else ""
        if short in by_repo_short:
            return by_repo_short[short]
        # 2. Jira key mentioned in commit/PR title (e.g. SCRUM-12)
        key = _extract_issue_key(log)
        if key and key.split("-")[0] in by_code:
            return by_code[key.split("-")[0]]

    if log.provider == "google_calendar":
        # Match completed Surge calendar meeting titles against assigned project code or name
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
        cleaned = re.sub(rf"^\[?{re.escape(issue_key)}\]?\s*[-:]?\s*", "", cleaned, flags=re.IGNORECASE).strip()
        if re.search(rf"\b{re.escape(issue_key)}\b", cleaned, flags=re.IGNORECASE):
            return cleaned
        return f"{issue_key}: {cleaned}" if cleaned else issue_key
    return cleaned


def _session_duration_seconds(session: _WorkCluster) -> float:
    explicit_mins = sum(
        int(l.duration_minutes or 0)
        for l in session.logs
        if l.duration_minutes is not None and l.duration_minutes > 0
    )
    if explicit_mins > 0:
        return float(explicit_mins * 60)
    return max(0.0, (session.max_time - session.min_time).total_seconds())


def _format_evidence(
    logs: list[RawActivityLogDTO],
    *,
    session_index: int = 1,
    session_count: int = 1,
    session_started_at: datetime | None = None,
    session_ended_at: datetime | None = None,
    session_duration_seconds: int | None = None,
) -> list[dict[str, Any]]:
    ordered = sorted(logs, key=lambda l: l.started_at)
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
        items.append(
            {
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
        )
    return items


def _calculate_daily_task_hours(task: _DailyTask) -> float:
    total_seconds = sum(_session_duration_seconds(s) for s in task.sessions)
    if total_seconds < 36.0:
        # Sub-minute activity (single log or rapid consecutive logs) -> minimum valid 0.01h (< 1m)
        return 0.01
    exact_hours = total_seconds / 3600.0
    return max(0.01, min(12.0, _round_hours(exact_hours)))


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


def group_logs_and_calculate_duration(
    raw_logs: list[RawActivityLogDTO],
    projects: list[ProjectSummaryDTO],
) -> list[SuggestedEntryDTO]:
    """
    Groups raw worktool logs into singular suggested timesheet entries:
    - Cross-references Jira + GitHub logs by task key, content tokens, and timestamp proximity
    - Maps each entry to its project (or None for Internal / Non-Project work)
    - Adds completed Surge Google Calendar events with their exact duration
    """
    suggestions: list[SuggestedEntryDTO] = []
    project_by_id = {p.id: p for p in projects}

    # Separate calendar events from task worklogs/commits
    calendar_logs: list[RawActivityLogDTO] = []
    work_logs: list[RawActivityLogDTO] = []
    for log in sorted(raw_logs, key=lambda l: l.started_at):
        if log.provider == "google_calendar":
            calendar_logs.append(log)
        else:
            work_logs.append(log)

    # ---- 1. Completed Surge Google Calendar Events ----
    for ev in calendar_logs:
        proj = _resolve_project_for_log(ev, projects)
        mins = ev.duration_minutes or 1
        hours = max(0.01, min(12.0, _round_hours(mins / 60.0)))
        suggestions.append(
            SuggestedEntryDTO(
                entry_date=ev.activity_date,
                project_id=proj.id if proj else None,
                task_key=_extract_issue_key(ev),
                title=ev.title[:220],
                notes="Completed Surge Calendar event",
                hours=hours,
                source=EntrySource.GOOGLE_CALENDAR,
                fingerprint=f"cal:{ev.external_id}",
                evidence=_format_evidence([ev]),
            )
        )

    # ---- 2. Cross-reference Jira + GitHub Logs into Task Sessions (Max 4-Min Gap) ----
    clusters: list[_WorkCluster] = []

    # Process strictly in chronological order so consecutive log gaps are measured accurately
    ordered_work = sorted(work_logs, key=lambda l: l.started_at)

    for log in ordered_work:
        proj = _resolve_project_for_log(log, projects)
        proj_id = proj.id if proj else None
        issue_key = _extract_issue_key(log)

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

        # Only clusters on the same day & project whose last log is within MAX_LOG_INTERVAL_SECONDS (4 min)
        # and without a conflicting task key are eligible to absorb this log.
        # Keep in-product Surge Portal (HR/IT) logs separated from Jira/GitHub clusters.
        is_portal_log = log.provider == "surge_portal"
        eligible: list[_WorkCluster] = []
        for c in clusters:
            if c.entry_date != log.activity_date or c.project_id != proj_id:
                continue
            c_is_portal = any(l.provider == "surge_portal" for l in c.logs)
            if is_portal_log != c_is_portal:
                continue
            if issue_key and c.task_key and c.task_key != issue_key:
                continue
            gap_seconds = max(0.0, (log.started_at - c.max_time).total_seconds())
            if gap_seconds <= MAX_LOG_INTERVAL_SECONDS:
                eligible.append(c)

        target_cluster: _WorkCluster | None = None

        # Pass A: Exact Jira issue key match within 4 minutes
        if issue_key and eligible:
            key_matches = [c for c in eligible if c.task_key == issue_key]
            if key_matches:
                target_cluster = max(key_matches, key=lambda c: c.max_time)

        # Pass B: Content token overlap (>= 2 shared keywords) within 4 minutes
        if target_cluster is None and log_tokens and eligible:
            best_overlap = 0
            for c in eligible:
                overlap = len(log_tokens & c.tokens)
                if overlap >= 2 and overlap > best_overlap:
                    best_overlap = overlap
                    target_cluster = c

        # Pass C: Timestamp proximity (<= 4 min) on same project & day with no conflicting task key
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
                    entry_date=log.activity_date,
                    project_id=proj_id,
                    task_key=issue_key,
                    primary_title=title[:220],
                    logs=[log],
                    tokens=set(log_tokens),
                )
            )

    # ---- 3. Combine sessions for the same task on the same day into ONE daily entry ----
    # Each 4-minute session remains distinct inside `task.sessions` so:
    # - Idle breaks (> 4 min) between sessions are NEVER counted as worked time
    # - Expanding the entry's logs clearly displays each separate session
    daily_tasks: list[_DailyTask] = []
    for session in clusters:
        session_has_jira = any(l.provider == "jira" for l in session.logs)
        matched_task: _DailyTask | None = None

        # Match by exact Jira issue key on same project & day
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

        # Or match by strong content token overlap (>= 2 shared keywords) when no conflicting task key
        if matched_task is None and session.tokens:
            best_overlap = 0
            for t in daily_tasks:
                if t.entry_date != session.entry_date or t.project_id != session.project_id:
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
        hours = _calculate_daily_task_hours(task)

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
        notes = (
            f"{session_prefix}Grouped from {' + '.join(summary_parts)}"
            if summary_parts
            else session_prefix.rstrip(" ·")
        )

        evidence: list[dict[str, Any]] = []
        for s_idx, sess in enumerate(ordered_sessions, start=1):
            evidence.extend(
                _format_evidence(
                    sess.logs,
                    session_index=s_idx,
                    session_count=session_count,
                    session_started_at=sess.min_time,
                    session_ended_at=sess.max_time,
                    session_duration_seconds=int(round(_session_duration_seconds(sess))),
                )
            )

        proj_code = project_by_id[task.project_id].code if task.project_id in project_by_id else "internal"
        if task.task_key:
            fingerprint = f"task:{proj_code}:{task.entry_date.isoformat()}:{task.task_key}"
        else:
            first_start = ordered_sessions[0].min_time.strftime("%H%M%S")
            fingerprint = f"task:{proj_code}:{task.entry_date.isoformat()}:session-{first_start}"

        suggestions.append(
            SuggestedEntryDTO(
                entry_date=task.entry_date,
                project_id=task.project_id,
                task_key=task.task_key,
                title=task.primary_title[:220],
                notes=notes,
                hours=hours,
                source=src,
                fingerprint=fingerprint[:200],
                evidence=evidence,
            )
        )

    suggestions.sort(key=lambda s: (s.entry_date, s.project_id or "~", s.title.lower()))
    return suggestions
