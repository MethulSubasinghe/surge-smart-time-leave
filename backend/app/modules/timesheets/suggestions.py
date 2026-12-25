"""
Pure suggestion builder (US18), following sprint-1-flow-concept.md 5.1.

Turns one employee's matched evidence into suggested timesheet lines per business day:
accepted meetings first, then Jira "In Progress" blocks, then GitHub sessions outside any
block, then unanswered/tentative meetings as "did you attend?" questions. Overlapping time
counts once (earlier placement wins), each line is rounded to the nearest 0.25h, the day is
capped at weekly_capacity_hours / 5 and what is left is Unassigned. Weekend days have cap 0
and get no lines, whatever their evidence. No database access.

Approved leave and holidays (US07) lower the day's cap, and work inside them is not suggested: a meeting,
block or session keeps only its part outside, and one with no part outside is dropped.

In Progress time belongs to the issue's assignee (integrations stores one row per person with a
role): "-> In Progress" opens a window only on the owner's rows (role assignee or both); the window
closes at the issue's next status change in that person's evidence, whoever made it. A move out of
In Progress is the owner's closer and never a point, even when its opener is not loaded.

Reviewer time comes from activity, never from queue time: other status changes are points, like a
commit or PR review. Every move a person made on someone else's issue (role actor) is a point, a
hand-back to In Progress or a move out of it included; a move made by someone else on the person's
own issue (role assignee) is never a point. Points on the same project join a session while the
gap is under 2h; a session runs from 30 min before its first point to its last.

In-app actions (US35, kind "app_action": onboarding, account and access decisions, project set-up, member
changes, timesheet approvals) are points too, on the project the person manages or on Internal. A session
is labelled "github" if it holds any GitHub event, else "jira" if it holds any Jira move, else "app"
(only in-app actions, type "admin"); mixed sessions keep the tool label, the stronger evidence.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from app.core.dates import BUSINESS_TZ
from app.core.working_time import LUNCH_END, LUNCH_START, WORK_END, WORK_START, day_limit
from app.modules.leave.contracts import TimeOff

QUARTER = 15 * 60  # seconds in 0.25h
SESSION_GAP = timedelta(hours=2)
SESSION_LEAD = timedelta(minutes=30)
GITHUB_KINDS = {"commit", "pull_request", "review"}
APP_KIND = "app_action"
IN_PROGRESS_STATUSES = {"in progress"}


@dataclass(frozen=True)
class EvidenceItem:
    """Shape of a matched integrations ActivityLog row (times may be UTC or any aware tz).

    For Jira transitions, callers must pass the issue key as `ref`, parsed from
    ActivityLog.external_event_id (`jira:<ISSUE-KEY>:<change_id>`), not resource_ref:
    transitions are paired into In Progress windows per ref, so a shared ref mixes issues.
    """

    id: str
    kind: str  # commit | pull_request | review | issue_transition | meeting | app_action
    project_id: str | None  # None = Internal (the employee placed it there)
    start: datetime  # ActivityLog.occurred_at
    end: datetime | None = None  # meetings only
    response: str | None = None  # meetings only
    ref: str = ""  # Jira issue key, pairs transitions into windows
    status_from: str | None = None
    status_to: str | None = None
    role: str | None = None  # Jira: actor | assignee | both (None behaves as both)
    access_until: datetime | None = None  # Jira: when IT revoked the access after this move, which ends its window


@dataclass(frozen=True)
class SuggestedLine:
    day: date
    project_id: str | None  # None = Internal
    type: str  # client meeting | development | admin
    source: str  # calendar | jira | github | app
    hours: Decimal
    flags: tuple[str, ...]  # did_you_attend | overlap | weak | estimate
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class DaySuggestion:
    day: date
    cap_hours: Decimal
    lines: tuple[SuggestedLine, ...]
    unassigned_hours: Decimal
    # (evidence ids, reason) for time that became no line, so the page can say why:
    # weekend | outside_hours | overlap | in_block | day_full | too_short | on_leave | holiday
    dropped: tuple[tuple[tuple[str, ...], str], ...] = ()


Interval = tuple[datetime, datetime]


def _local(dt: datetime) -> datetime:
    # Naive values are UTC, as in app.core.dates.business_date.
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(BUSINESS_TZ)


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=BUSINESS_TZ)


def _subtract(pieces: list[Interval], cuts: list[Interval]) -> list[Interval]:
    for cs, ce in cuts:
        pieces = [p for s, e in pieces for p in ((s, min(e, cs)), (max(s, ce), e)) if p[0] < p[1]]
    return pieces


def _seconds(pieces: list[Interval]) -> int:
    return int(sum((e - s).total_seconds() for s, e in pieces))


def _in_progress(status: str | None) -> bool:
    return (status or "").casefold() in IN_PROGRESS_STATUSES


def _is_point(i: EvidenceItem) -> bool:
    if i.kind in GITHUB_KINDS or i.kind == APP_KIND or (i.kind == "issue_transition" and i.role == "actor"):
        return True
    # The owner's openers and closers make blocks; the assignee row of someone else's move is not their activity.
    return (i.kind == "issue_transition" and i.role != "assignee"
            and not _in_progress(i.status_to) and not _in_progress(i.status_from))


def _jira_windows(items: list[EvidenceItem]) -> list[tuple[EvidenceItem, datetime | None, str | None]]:
    """(opening transition, close time or None, closing id) for each In Progress window."""
    by_ref: dict[str, list[EvidenceItem]] = {}
    for it in sorted(items, key=lambda i: _local(i.start)):
        by_ref.setdefault(it.ref, []).append(it)
    windows = []
    for seq in by_ref.values():
        for i, it in enumerate(seq):
            if it.role != "actor" and _in_progress(it.status_to):
                nxt = seq[i + 1] if i + 1 < len(seq) else None
                windows.append((it, _local(nxt.start) if nxt else None, nxt.id if nxt else None))
    return windows


def week_limits(
    weekly_capacity_hours: float | Decimal, week_start: date, time_off: Sequence[TimeOff]
) -> dict[date, Decimal]:
    """Hours that can be worked on each day of the week: the daily limit less leave and holidays, never below 0."""
    limits = {d: day_limit(weekly_capacity_hours, d) for d in (week_start + timedelta(days=n) for n in range(7))}
    for off in time_off:
        limits[off.day] = max(limits[off.day] - off.hours, Decimal(0))
    return limits


def build_suggestions(
    items: list[EvidenceItem],
    *,
    week_start: date,
    weekly_capacity_hours: float | Decimal,
    working_hours: tuple[time, time] = (WORK_START, WORK_END),
    lunch: tuple[time, time] = (LUNCH_START, LUNCH_END),
    now: datetime | None = None,
    time_off: Sequence[TimeOff] = (),
) -> dict[date, DaySuggestion]:
    """Suggestions for each day of the Saturday-Friday week.

    Pass only evidence placed on a project or on Internal (project_id None): needs_project,
    ambiguous and dismissed rows must stay out, so their time is Unassigned.

    Days outside the week are dropped, but a Jira window opened before week_start still fills
    the week, so the caller must load evidence from 7 days before week_start. `now` ends windows
    still In Progress (default: the week's Friday at the end of working hours).
    """
    # shortcut: a window opened more than 7 days before week_start is missed, load from its opener if that matters.
    limits = week_limits(weekly_capacity_hours, week_start, time_off)
    days = list(limits)
    off_reason = {o.day: "holiday" if o.kind == "holiday" else "on_leave" for o in time_off}
    blocked: dict[date, list[Interval]] = {}
    for o in time_off:
        blocked.setdefault(o.day, []).append((_at(o.day, o.start), _at(o.day, o.end)))

    def is_off(t: datetime) -> bool:
        return t.date() in off_reason and (not limits[t.date()] or any(s <= t < e for s, e in blocked[t.date()]))

    now = _local(now) if now else _at(days[-1], working_hours[1])
    # (day, priority, start, project, type, source, pieces, flags, evidence ids)
    candidates: list[tuple] = []

    meetings = [
        i for i in items
        if i.kind == "meeting" and i.end and (i.response or "").casefold() not in ("declined", "cancelled")
    ]
    for m in meetings:
        response = (m.response or "").casefold()
        s, e = _local(m.start), _local(m.end)
        accepted = response == "accepted"
        candidates.append((s.date(), 0 if accepted else 3, s, m.project_id, "client meeting",
                           "calendar", [(s, e)], () if accepted else ("did_you_attend",), (m.id,)))

    # Raw windows with their project: same-project GitHub points inside them add nothing.
    blocks: list[tuple[datetime, datetime, str]] = []
    # Only same-project commits, PRs, reviews and accepted meetings prove a block; a tentative one cannot.
    activity = [i for i in items if i.kind in GITHUB_KINDS] + [
        m for m in meetings if (m.response or "").casefold() == "accepted"
    ]
    for opening, close, close_id in _jira_windows([i for i in items if i.kind == "issue_transition"]):
        project_id, start = opening.project_id, _local(opening.start)
        end = close or now  # closed and unclosed windows follow the same per-day rule below
        # shortcut: stays cut after a new grant until the issue is moved to In Progress again, reopen it if that matters.
        if opening.access_until:  # later moves are not matched, so the window would never close (US31)
            end = min(end, _local(opening.access_until))
        blocks.append((start, end, project_id))
        day = start.date()
        while day <= end.date():
            # Each day's piece is clipped to working hours less lunch and judged on its own activity.
            lo, hi = max(start, _at(day, working_hours[0])), min(end, _at(day, working_hours[1]))
            inside = tuple(a.id for a in activity if a.project_id == project_id
                           and lo <= _local(a.start) < hi and not is_off(_local(a.start)))
            pieces = _subtract([(lo, hi)], [(_at(day, lunch[0]), _at(day, lunch[1]))])  # also drops an empty clip
            candidates.append((day, 1, start, project_id, "development", "jira", pieces,
                               () if inside else ("weak",), (opening.id, *((close_id,) if close_id else ()), *inside)))
            day += timedelta(days=1)

    points: dict[str, list[EvidenceItem]] = {}
    in_block: dict[tuple[date, str], list[str]] = {}
    for p in sorted(filter(_is_point, items), key=lambda i: _local(i.start)):
        if not any(s <= _local(p.start) < e and pid == p.project_id for s, e, pid in blocks):
            points.setdefault(p.project_id, []).append(p)
        else:
            t = _local(p.start)
            in_block.setdefault((t.date(), off_reason[t.date()] if is_off(t) else "in_block"), []).append(p.id)
    for project_id, seq in points.items():
        sessions: list[list[EvidenceItem]] = []
        for p in seq:
            if sessions and _local(p.start) - _local(sessions[-1][-1].start) < SESSION_GAP:
                sessions[-1].append(p)
            else:
                sessions.append([p])
        for sess in sessions:
            s, e = _local(sess[0].start) - SESSION_LEAD, _local(sess[-1].start)
            kinds = {p.kind for p in sess}
            source = "github" if kinds & GITHUB_KINDS else "app" if kinds == {APP_KIND} else "jira"
            candidates.append((_local(sess[0].start).date(), 2, s, project_id,
                               "admin" if source == "app" else "development", source,
                               [(s, e)], ("estimate",), tuple(p.id for p in sess)))

    result: dict[date, DaySuggestion] = {}
    for day in days:
        cap = int(limits[day] * 4)  # in whole quarters
        left, taken, lines = cap, [], []
        dropped = [(tuple(ids), reason) for (d, reason), ids in in_block.items() if d == day]
        for _, _, _, project_id, type_, source, pieces, flags, ids in sorted(
            (c for c in candidates if c[0] == day), key=lambda c: (c[1], c[2])
        ):
            if not cap:
                dropped.append((ids, off_reason.get(day, "weekend")))
                continue
            if pieces and day in blocked:
                pieces = _subtract(pieces, blocked[day])
                if not pieces:
                    dropped.append((ids, off_reason[day]))
                    continue
            free = _subtract(pieces, taken)
            taken += free
            if _seconds(free) < _seconds(pieces):  # lost time to an earlier-placed line
                flags = (*flags, "overlap")
            quarters = min((_seconds(free) + QUARTER // 2) // QUARTER, left)  # nearest 0.25h, ties up
            # 0h lines stay only for meetings, so the employee still sees the question.
            if quarters or "did_you_attend" in flags or (source == "calendar" and "overlap" in flags):
                left -= quarters
                lines.append(SuggestedLine(day, project_id, type_, source, Decimal(quarters) / 4, flags, ids))
            elif not pieces:
                dropped.append((ids, "outside_hours"))
            elif _seconds(free) >= QUARTER // 2:
                dropped.append((ids, "day_full"))
            else:
                dropped.append((ids, "overlap" if "overlap" in flags else "too_short"))
        result[day] = DaySuggestion(day, Decimal(cap) / 4, tuple(lines), Decimal(left) / 4, tuple(dropped))
    return result
