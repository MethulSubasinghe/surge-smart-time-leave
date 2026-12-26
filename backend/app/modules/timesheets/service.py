from collections import defaultdict
from collections.abc import Collection
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.dates import business_day_start, business_today
from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.contracts import EvidenceDTO, integrations_contract
from app.modules.leave.contracts import LeavePeriod, TimeOff, leave_contract, week_start as week_of
from app.modules.projects.contracts import AccessRevocationDTO, projects_contract
from app.modules.timesheets.models import (
    ApprovalDecision,
    GroupApproval,
    LeaveEntry,
    LineSource,
    LineStatus,
    Timesheet,
    TimesheetLine,
    TimesheetStatus,
    VarianceReason,
    VarianceSetting,
)
from app.modules.timesheets.repository import timesheet_repo
from app.modules.timesheets.schemas import (
    ApprovalDecisionOut,
    ApprovalGroupOut,
    ApprovalLineOut,
    ApprovalOut,
    DayOut,
    GroupOut,
    LeaveCorrectionNeededOut,
    LeaveCorrectionOut,
    LeaveCorrectionRequest,
    LeaveWeekHoursOut,
    LineOut,
    LineUpdateRequest,
    ManualLineRequest,
    ProjectHoursOut,
    ReturnRequest,
    SubmitRequest,
    TimeOffOut,
    TimesheetOut,
    VarianceSettings,
)
from app.modules.timesheets.suggestions import DaySuggestion, EvidenceItem, SuggestedLine, build_suggestions, week_limits

QUARTER = Decimal("0.25")
DEFAULT_VARIANCE_HOURS, DEFAULT_VARIANCE_PERCENT = Decimal(4), 20  # until HR changes them (US33)
MAX_DAY_HOURS = Decimal(12)  # normal hours plus overtime on one day (US36)
OVERTIME = "overtime"  # the flag of an overtime line
EDITABLE = {TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _week_days(week_start: date) -> list[date]:
    return [week_start + timedelta(days=n) for n in range(7)]


def _item(e: EvidenceDTO, revocations: list[AccessRevocationDTO]) -> EvidenceItem:
    return EvidenceItem(
        id=e.id,
        kind=e.event_type,
        project_id=e.project_id,
        start=e.occurred_at,
        end=e.ends_at,
        response=e.response,
        ref=e.issue_key,
        status_from=e.status_from,
        status_to=e.status_to,
        role=e.role,
        access_until=min(
            (r.revoked_at for r in revocations if r.kind == "jira_project" and r.project_id == e.project_id
             and r.ref == e.resource_ref and r.revoked_at >= e.occurred_at),
            default=None,
        ) if e.event_type == "issue_transition" else None,
    )


def _counts(ln: TimesheetLine) -> bool:
    """Removed lines and unanswered 'did you attend?' lines are not hours yet (US16-03)."""
    unanswered = ln.status == LineStatus.SUGGESTED.value and "did_you_attend" in (ln.flags or [])
    return ln.status != LineStatus.REMOVED.value and not unanswered


def _is_overtime(ln: TimesheetLine) -> bool:
    return OVERTIME in (ln.flags or [])


def _day_totals(lines: list[TimesheetLine], *, overtime: bool = False) -> dict[date, Decimal]:
    """Normal hours per day, or the overtime hours: never both together."""
    totals: dict[date, Decimal] = {}
    for ln in lines:
        if _counts(ln) and _is_overtime(ln) == overtime:
            totals[ln.day] = totals.get(ln.day, Decimal(0)) + ln.hours
    return totals


def _week_hours(lines: list[TimesheetLine]) -> dict[str, float]:
    return {"normal_hours": float(sum(_day_totals(lines).values())),
            "overtime_hours": float(sum(_day_totals(lines, overtime=True).values()))}


def _overtime_day_limit(day: date, cap: Decimal, time_off: list[TimeOff]) -> Decimal:
    """
    Most normal hours plus overtime on a day with overtime: 12h less approved leave, and 0 when leave takes the
    whole day. A holiday takes nothing off: someone who works on it records all of it as overtime.
    """
    leave = sum((o.hours for o in time_off if o.day == day and o.kind == "leave"), Decimal(0))
    return Decimal(0) if leave and not cap else max(MAX_DAY_HOURS - leave, Decimal(0))


def _check_overtime_reason(note: str) -> None:
    if len(note) < 3:
        raise _unprocessable("Overtime needs a reason in the note, at least 3 characters.")


def _unprocessable(detail) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _line_out(ln: TimesheetLine) -> LineOut:
    return LineOut(
        id=ln.id,
        day=ln.day,
        project_id=ln.project_id,
        type=ln.type,
        hours=float(ln.hours),
        source=LineSource(ln.source),
        status=LineStatus(ln.status),
        was_hours=float(ln.was_hours) if ln.was_hours is not None else None,
        note=ln.note,
        evidence_ids=list(ln.evidence_ids or []),
        flags=list(ln.flags or []),
        overtime=_is_overtime(ln),
    )


def _grouped(db: Session, lines: list[TimesheetLine]) -> list[tuple[str | None, str, list[TimesheetLine]]]:
    """(project_id, name, lines) per project by name, then Internal last."""
    by_project: dict[str | None, list[TimesheetLine]] = {}
    for ln in lines:
        by_project.setdefault(ln.project_id, []).append(ln)
    groups = []
    for project_id, group_lines in by_project.items():
        if project_id is not None:
            project = projects_contract.get_project_summary(db, project_id)
            groups.append((project_id, project.name if project else "Unknown project", group_lines))
    groups.sort(key=lambda g: g[1])
    groups.append((None, "Internal", by_project.get(None, [])))
    return groups


def _variance_setting(db: Session, *, for_update: bool = False) -> VarianceSetting:
    return timesheet_repo.get_variance_setting(db, for_update=for_update) or VarianceSetting(
        id=1, hours=DEFAULT_VARIANCE_HOURS, percent=DEFAULT_VARIANCE_PERCENT)


def _needs_reason(allocated: Decimal, actual: Decimal, limits: VarianceSetting) -> bool:
    """Strictly more than either limit; an allocation of 0 has no percentage, so only the hours limit applies."""
    diff = abs(actual - allocated)
    return diff > limits.hours or (allocated > 0 and diff * 100 > allocated * limits.percent)


def _project_hours(db: Session, sheet: Timesheet, lines: list[TimesheetLine]) -> list[ProjectHoursOut]:
    """Live allocations while the sheet is editable, the ones copied at submission afterwards."""
    saved = {r.project_id: r for r in timesheet_repo.list_variance_reasons(db, timesheet_id=sheet.id)}
    if sheet.status in EDITABLE:
        allocated = {a.project_id: a.hours for a in projects_contract.list_allocations(
            db, week_start=sheet.week_start, user_id=sheet.user_id)}
    else:
        allocated = {project_id: r.allocated_hours for project_id, r in saved.items()}
    actual: dict[str, Decimal] = {}
    for ln in lines:
        if ln.project_id and _counts(ln):
            actual[ln.project_id] = actual.get(ln.project_id, Decimal(0)) + ln.hours
    result = []
    for project_id in allocated.keys() | actual.keys():
        project = projects_contract.get_project_summary(db, project_id)
        result.append(ProjectHoursOut(
            project_id=project_id,
            project_code=project.code if project else "",
            name=project.name if project else "Unknown project",
            allocated_hours=allocated.get(project_id),
            actual_hours=actual.get(project_id, 0),
            variance_reason=(saved[project_id].reason or None) if project_id in saved else None,
        ))
    return sorted(result, key=lambda p: (p.name, p.project_id))


def _live_time_off(db: Session, employee: UserSummaryDTO, week_start: date) -> list[TimeOff]:
    return leave_contract.time_off(
        db, user_id=employee.id, weekly_capacity_hours=employee.weekly_capacity_hours,
        start=week_start, end=week_start + timedelta(days=6))


def _saved_time_off(db: Session, sheet: Timesheet) -> list[TimeOff]:
    return [TimeOff(e.day, e.kind, e.hours, e.start_time, e.end_time, e.leave_request_id)
            for e in timesheet_repo.list_leave_entries(db, timesheet_id=sheet.id)]


def _time_off(db: Session, employee: UserSummaryDTO, sheet: Timesheet) -> list[TimeOff]:
    """Leave and holidays of the week: live while the sheet is editable, as saved at submission afterwards (US07)."""
    return _live_time_off(db, employee, sheet.week_start) if sheet.status in EDITABLE else _saved_time_off(db, sheet)


def _missing_leave(db: Session, employee: UserSummaryDTO, sheet: Timesheet, request_id: str) -> Decimal:
    """
    Hours of this approved leave on days where the submitted sheet has neither it nor a holiday. Compared by
    day: the hours of a day also change with the person's weekly hours, and that needs no correction.
    """
    # A saved holiday that HR deleted later still counts as covered: that is a holiday change, not missing leave.
    saved = {o.day for o in _saved_time_off(db, sheet) if o.leave_request_id in (request_id, None)}
    return sum((o.hours for o in _live_time_off(db, employee, sheet.week_start)
                if o.leave_request_id == request_id and o.day not in saved), Decimal(0))


def _removed_leave(db: Session, sheet: Timesheet, leave: LeavePeriod) -> Decimal:
    """Hours the submitted sheet still shows on days that are no longer part of this leave."""
    return sum((o.hours for o in _saved_time_off(db, sheet)
                if o.leave_request_id == leave.request_id and o.day not in leave.days), Decimal(0))


def _in_locked_week(db: Session, user_id: str, days: Collection[date]) -> bool:
    """The week guard of leave (D5). It only reads: see register_week_guard."""
    locked = timesheet_repo.list_locked(db, user_id=user_id, start=week_of(min(days)), end=max(days))
    return not {s.week_start for s in locked}.isdisjoint(week_of(d) for d in days)


def _send_back(sheet: Timesheet, steps: list[GroupApproval], reason: str) -> None:
    """The sheet is the employee's again and its chain is history: resubmission starts a fresh one."""
    for step in steps:
        if step.decision in (ApprovalDecision.PENDING.value, ApprovalDecision.APPROVED.value):
            step.decision = ApprovalDecision.SUPERSEDED.value
    sheet.status, sheet.return_reason = TimesheetStatus.RETURNED.value, reason


def _time_off_out(time_off: list[TimeOff]) -> list[TimeOffOut]:
    return [TimeOffOut(day=o.day, kind=o.kind, hours=o.hours, start=o.start, end=o.end) for o in time_off]


def _answered_elsewhere(db: Session, sheet: Timesheet) -> set[str]:
    return timesheet_repo.list_answered_elsewhere(db, user_id=sheet.user_id, timesheet_id=sheet.id)


def _suggestion_key(s: TimesheetLine | SuggestedLine) -> tuple:
    return s.day, s.project_id, s.source, tuple(sorted(s.evidence_ids or []))


def _source_label(ln: TimesheetLine) -> str:
    if ln.source == LineSource.MANUAL.value:
        return "manual"
    if ln.status == LineStatus.EDITED.value:
        return f"edited (was {float(ln.was_hours):g}h)"
    return "from app activity" if ln.source == LineSource.APP.value else "from activity"


def _group_label(db: Session, project_id: str | None) -> str:
    if project_id is None:
        return "Internal"
    project = projects_contract.get_project_summary(db, project_id)
    return project.code if project else "an unknown project"


def _pm_pending(rows: list[GroupApproval]) -> bool:
    return any(r.project_id is not None and r.decision == ApprovalDecision.PENDING.value for r in rows)


def _publish(db: Session, name: str, sheet: Timesheet, **payload) -> None:
    event_bus.publish(DomainEvent(
        name=name,
        payload={"timesheet_id": sheet.id, "user_id": sheet.user_id,
                 "week_start": sheet.week_start.isoformat(), **payload},
        db=db,
    ))


class TimesheetService:
    """Weekly timesheet: suggestions refreshed on every open of an editable sheet, line edits, manual lines and submission."""

    def _get_actor_summary(self, db: Session, user_id: str) -> UserSummaryDTO:
        summary = identity_contract.get_user_summary(db, user_id)
        if summary is None or not summary.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or no longer exists.",
            )
        return summary

    def _deny(
        self, db: Session, actor: UserSummaryDTO, ctx: RequestContext, detail: str, *, metadata: dict | None = None
    ) -> None:
        identity_contract.record_audit_log(
            db,
            event_type="rbac.denied",
            status="denied",
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata or {},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def _audit(
        self, db: Session, actor: UserSummaryDTO, ctx: RequestContext, event_type: str, sheet: Timesheet,
        detail: str, metadata: dict,
    ) -> None:
        """detail is read by auditors: hours, days, project codes and reasons only, never line notes or titles."""
        identity_contract.record_audit_log(
            db,
            event_type=event_type,
            status="success",
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=sheet.user_id,  # the employee, so the audit viewer can filter by person
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata,
        )

    def _editable_sheet(self, db: Session, actor: UserSummaryDTO, timesheet_id: str) -> Timesheet:
        # Locked: a second submit, or an edit racing it, waits here and then gets the 409 below.
        sheet = timesheet_repo.get(db, timesheet_id, for_update=True)
        if sheet is None or sheet.user_id != actor.id:
            # Someone else's timesheet looks exactly like a missing one.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        if sheet.status not in EDITABLE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This timesheet is {sheet.status} and can no longer be edited.",
            )
        return sheet

    def _check_hours(self, hours: Decimal) -> None:
        if hours % QUARTER:
            raise _unprocessable("Hours must be in 0.25h steps.")

    def _check_cap(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, time_off: list[TimeOff], day: date, hours: Decimal,
        *, overtime: bool, exclude: str | None = None,
    ) -> None:
        """Whether these hours still fit on the day, as normal hours or as overtime."""
        lines = [ln for ln in timesheet_repo.list_lines(db, timesheet_id=sheet.id) if ln.id != exclude]
        total = _day_totals(lines).get(day, Decimal(0))
        extra = _day_totals(lines, overtime=True).get(day, Decimal(0))
        cap = week_limits(actor.weekly_capacity_hours, sheet.week_start, time_off)[day]
        if overtime:
            extra += hours
        else:
            total += hours
            if total > cap:
                why = " after leave or a holiday" if any(o.day == day for o in time_off) else ""
                raise _unprocessable(f"{day.isoformat()} would total {total:g}h, over its {float(cap):g}h cap{why}.")
        if not extra:
            return  # without overtime only the normal limit applies
        limit = _overtime_day_limit(day, cap, time_off)
        if not limit:
            raise _unprocessable(f"{day.isoformat()} is a full day of approved leave, so it cannot have overtime.")
        if total + extra > limit:
            why = " after leave" if limit < MAX_DAY_HOURS else ""
            raise _unprocessable(f"{day.isoformat()} would total {float(total + extra):g}h with overtime, "
                                 f"over the {float(limit):g}h limit for one day{why}.")

    def _deny_intern_overtime(self, db: Session, actor: UserSummaryDTO, ctx: RequestContext) -> None:
        if actor.is_intern:
            self._deny(db, actor, ctx, "Interns cannot record overtime.")

    # ---------- Read ----------

    def get_my_week(self, db: Session, actor_user_id: str, week_start: date) -> TimesheetOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if week_start.weekday() != 5:
            raise _unprocessable("week_start must be a Saturday (weeks run Saturday to Friday).")
        integrations_contract.sync_live_calendar_if_due(db, user_id=actor.id)  # before the sheet is locked
        sheet = timesheet_repo.get_for_week(db, user_id=actor.id, week_start=week_start)
        if sheet is None:
            sheet = Timesheet(user_id=actor.id, week_start=week_start)
            try:
                timesheet_repo.add(db, sheet)
            except IntegrityError:  # a simultaneous first open created it: use that one
                db.rollback()
                sheet = timesheet_repo.get_for_week(db, user_id=actor.id, week_start=week_start)
        time_off = _time_off(db, actor, sheet)
        elsewhere = _answered_elsewhere(db, sheet)
        if sheet.status in EDITABLE and identity_contract.get_privacy_flags(db, actor.id).timesheet_suggestions_enabled:
            self._sync_suggestions(db, actor, sheet, time_off, elsewhere)
        db.commit()
        return self._serialize(db, actor, sheet, time_off, synced=True, elsewhere=elsewhere)

    def _build_week(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, time_off: list[TimeOff], elsewhere: set[str]
    ) -> tuple[list[EvidenceItem], dict[date, DaySuggestion]]:
        start = business_day_start(sheet.week_start)
        end = start + timedelta(days=7)
        # From 7 days earlier, so a Jira window opened last week still fills this one (suggestions.py).
        evidence = integrations_contract.list_evidence_for_user(
            db, user_id=actor.id, start_utc=start - timedelta(days=7), end_utc=end
        )
        now = _utcnow()
        revocations = projects_contract.list_access_revocations(db, user_id=actor.id)
        items = [_item(e, revocations) for e in evidence if e.match_status in ("matched", "internal") and e.occurred_at < now]
        # A meeting that moved here after it was confirmed in another week takes no time and is not suggested again.
        week = build_suggestions(
            [i for i in items if i.id not in elsewhere],
            week_start=sheet.week_start,
            weekly_capacity_hours=actor.weekly_capacity_hours,
            now=now if now < end else None,  # an unfinished week ends open Jira windows now
            time_off=time_off,
        )
        return items, week

    def _evidence_notes(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, lines: list[TimesheetLine],
        time_off: list[TimeOff], elsewhere: set[str] | None, *, synced: bool,
    ) -> dict[str, str]:
        """Why placed evidence is on no line. It explains the builder's result and never changes the sheet."""
        if not identity_contract.get_privacy_flags(db, actor.id).timesheet_suggestions_enabled:
            return {}
        if elsewhere is None:
            elsewhere = _answered_elsewhere(db, sheet)
        items, week = self._build_week(db, actor, sheet, time_off, elsewhere)
        notes = {i.id: "not_attending" for i in items if (i.response or "").casefold() in ("declined", "cancelled")}
        for day in week.values():
            for ids, reason in day.dropped:
                notes.update(dict.fromkeys(ids, reason))
        editable = sheet.status in EDITABLE
        notes.update((i.id, "covered") for i in items if i.id in elsewhere)
        for day in week.values():  # last: a window dropped on one day may have a line on another
            for s in day.lines:
                for evidence_id in s.evidence_ids:
                    if editable and not synced:
                        notes.pop(evidence_id, None)  # new since the page was opened: a line follows on the next open
                    else:
                        notes[evidence_id] = "covered" if editable else "locked"
        for ln in lines:
            for evidence_id in ln.evidence_ids or []:
                notes.pop(evidence_id, None)
        return notes

    def _leave_changed_days(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, lines: list[TimesheetLine], time_off: list[TimeOff]
    ) -> set[date]:
        """Days with time off where a suggestion on the employee's page is no longer what the builder gives (US07)."""
        off_days = {o.day for o in time_off}
        suggested = [ln for ln in lines if ln.day in off_days and ln.status == LineStatus.SUGGESTED.value]
        if not suggested or not identity_contract.get_privacy_flags(db, actor.id).timesheet_suggestions_enabled:
            return set()
        _, week = self._build_week(db, actor, sheet, time_off, _answered_elsewhere(db, sheet))
        current = {(_suggestion_key(s), s.hours) for d in off_days for s in week[d].lines}
        return {ln.day for ln in suggested if (_suggestion_key(ln), ln.hours) not in current}

    def _sync_suggestions(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, time_off: list[TimeOff], elsewhere: set[str]
    ) -> None:
        """Rebuild the week from evidence; lines the employee touched stay, untouched suggestions follow the evidence."""
        _, week = self._build_week(db, actor, sheet, time_off, elsewhere)

        kept, stale = [], {}
        for ln in timesheet_repo.list_lines(db, timesheet_id=sheet.id):
            if ln.status != LineStatus.SUGGESTED.value or ln.source == LineSource.MANUAL.value:
                kept.append(ln)  # confirmed, edited, removed or manual
            else:
                stale.setdefault(_suggestion_key(ln), []).append(ln)
        # Calendar vs work (jira + github): a confirmed Jira line lists the meeting inside its window, but the
        # meeting keeps its own line; a session relabelled github <-> jira is still the same work.
        def bucket(source: str) -> str:
            return source if source == LineSource.CALENDAR.value else "work"

        # A kept session (estimate) covers only sessions: its commit later landing in a Jira block must not hide the block.
        covered: dict[tuple[str, bool], set] = {}
        # A Jira block has one line per day, all naming the move that opened it, so an answer counts for its own day
        # only. Everything else is on one day, and stays answered even if that day changes.
        block_days: set[tuple[date, str]] = set()
        for ln in kept:
            b, estimate = bucket(ln.source), "estimate" in (ln.flags or [])
            covered.setdefault((b, estimate), set()).update(ln.evidence_ids or [])
            if (b, estimate) == ("work", False):
                block_days.update((ln.day, i) for i in ln.evidence_ids or [])

        for day in week.values():
            for s in day.lines:
                b = bucket(s.source)
                if (b, "estimate" in s.flags) == ("work", False):
                    answered = any((s.day, i) in block_days for i in s.evidence_ids)
                else:
                    answered = covered.get((b, False), set()).intersection(s.evidence_ids) or (
                        "estimate" in s.flags and covered.get((b, True), set()).intersection(s.evidence_ids)
                    )
                if answered:
                    continue  # the employee already answered for this evidence
                same = stale.get(_suggestion_key(s))
                if same:
                    ln = same.pop()
                    ln.type, ln.hours, ln.flags = s.type, s.hours, list(s.flags)
                    continue
                timesheet_repo.add(db, TimesheetLine(
                    timesheet_id=sheet.id, day=s.day, project_id=s.project_id, type=s.type, hours=s.hours,
                    source=s.source, status=LineStatus.SUGGESTED.value,
                    evidence_ids=list(s.evidence_ids), flags=list(s.flags),
                ))
        for leftovers in stale.values():
            for ln in leftovers:
                timesheet_repo.delete(db, ln)

    def _serialize(
        self, db: Session, actor: UserSummaryDTO, sheet: Timesheet, time_off: list[TimeOff], *, synced: bool = False,
        elsewhere: set[str] | None = None,
    ) -> TimesheetOut:
        lines = timesheet_repo.list_lines(db, timesheet_id=sheet.id)
        totals, overtime = _day_totals(lines), _day_totals(lines, overtime=True)
        days = []
        for day, cap in week_limits(actor.weekly_capacity_hours, sheet.week_start, time_off).items():
            total = totals.get(day, Decimal(0))
            days.append(DayOut(day=day, cap_hours=float(cap), total_hours=float(total),
                               unassigned_hours=float(max(cap - total, Decimal(0))),
                               overtime_hours=float(overtime.get(day, 0))))

        groups = [GroupOut(project_id=p, name=name, lines=[_line_out(ln) for ln in group_lines])
                  for p, name, group_lines in _grouped(db, lines)]

        return TimesheetOut(
            id=sheet.id,
            user_id=sheet.user_id,
            week_start=sheet.week_start,
            status=TimesheetStatus(sheet.status),
            submitted_at=sheet.submitted_at,
            return_reason=sheet.return_reason,
            **_week_hours(lines),
            days=days,
            groups=groups,
            allocations=_project_hours(db, sheet, lines),
            time_off=_time_off_out(time_off),
            evidence_notes=self._evidence_notes(db, actor, sheet, lines, time_off, elsewhere, synced=synced),
        )

    # ---------- Write ----------

    def add_manual_line(
        self, db: Session, actor_user_id: str, timesheet_id: str, payload: ManualLineRequest, ctx: RequestContext
    ) -> TimesheetOut:
        actor = self._get_actor_summary(db, actor_user_id)
        sheet = self._editable_sheet(db, actor, timesheet_id)
        if payload.overtime:
            self._deny_intern_overtime(db, actor, ctx)
            _check_overtime_reason(payload.note)
        if payload.day not in _week_days(sheet.week_start):
            raise _unprocessable("The day is outside this timesheet's week.")
        if payload.day > business_today():
            raise _unprocessable("Future days cannot be logged yet.")
        self._check_hours(payload.hours)
        time_off = _time_off(db, actor, sheet)
        self._check_cap(db, actor, sheet, time_off, payload.day, payload.hours, overtime=payload.overtime)
        if payload.project_id and not projects_contract.is_member(
            db, user_id=actor.id, project_id=payload.project_id, on_date=payload.day
        ):
            raise _unprocessable(f"You were not a member of that project on {payload.day.isoformat()}.")
        line = TimesheetLine(
            timesheet_id=sheet.id,
            day=payload.day,
            project_id=payload.project_id,
            type=payload.type.strip(),
            hours=payload.hours,
            source=LineSource.MANUAL.value,
            status=LineStatus.CONFIRMED.value,
            note=payload.note,
            flags=[OVERTIME] if payload.overtime else [],
        )
        timesheet_repo.add(db, line)
        self._audit(db, actor, ctx, "timesheet.line_added", sheet,
                    f"Added {payload.hours:g}h of {line.type}{' overtime' if payload.overtime else ''} on {payload.day.isoformat()} "
                    f"to {_group_label(db, payload.project_id)}", {
            "timesheet_id": sheet.id, "line_id": line.id, "day": payload.day.isoformat(),
            "project_id": payload.project_id, "hours": str(payload.hours),
            **({"overtime": True} if payload.overtime else {}),
        })
        db.commit()
        return self._serialize(db, actor, sheet, time_off)

    def update_line(
        self, db: Session, actor_user_id: str, line_id: str, payload: LineUpdateRequest, ctx: RequestContext
    ) -> TimesheetOut:
        actor = self._get_actor_summary(db, actor_user_id)
        line = timesheet_repo.get_line(db, line_id)
        sheet = timesheet_repo.get(db, line.timesheet_id) if line else None
        if line is None or sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Line not found.")
        self._editable_sheet(db, actor, sheet.id)
        db.expire(line)  # another request may have changed or deleted it before the lock
        if (line := timesheet_repo.get_line(db, line_id)) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Line not found.")

        if line.status == LineStatus.REMOVED.value and payload.hours is not None and payload.status != "confirmed":
            raise _unprocessable("Restore the line first.")
        overtime = _is_overtime(line)
        if overtime and payload.note is not None:
            _check_overtime_reason(payload.note)
        hours = line.hours if payload.hours is None else payload.hours
        self._check_hours(hours)
        old_counted = line.hours if _counts(line) else Decimal(0)
        if hours != line.hours and line.source != LineSource.MANUAL.value and line.was_hours is None:
            line.was_hours = line.hours  # keep the original suggestion for the approver
        if payload.status == LineStatus.REMOVED.value:
            new_status = LineStatus.REMOVED.value
        elif line.was_hours is not None and line.was_hours != hours:
            new_status = LineStatus.EDITED.value
        elif payload.status == LineStatus.CONFIRMED.value or hours != line.hours:
            new_status = LineStatus.CONFIRMED.value
        else:
            new_status = line.status
        time_off = _time_off(db, actor, sheet)
        if new_status != LineStatus.REMOVED.value and hours > old_counted:  # cutting hours never needs the cap check
            if overtime:
                self._deny_intern_overtime(db, actor, ctx)
            self._check_cap(db, actor, sheet, time_off, line.day, hours, overtime=overtime, exclude=line.id)

        before = {"old_status": line.status, "old_hours": str(line.hours)}
        line.hours, line.status = hours, new_status
        if payload.note is not None:
            line.note = payload.note
        self._audit(db, actor, ctx, "timesheet.line_edited", sheet,
                    f"Line on {line.day.isoformat()} ({_group_label(db, line.project_id)}) set to {hours:g}h, {new_status}", {
            "timesheet_id": sheet.id, "line_id": line.id, "status": new_status, "hours": str(hours),
            "was_hours": str(line.was_hours) if line.was_hours is not None else None, **before,
        })
        db.commit()
        return self._serialize(db, actor, sheet, time_off)

    def submit(
        self, db: Session, actor_user_id: str, timesheet_id: str, payload: SubmitRequest, ctx: RequestContext
    ) -> TimesheetOut:
        actor = self._get_actor_summary(db, actor_user_id)
        sheet = self._editable_sheet(db, actor, timesheet_id)
        if sheet.week_start > business_today():
            raise _unprocessable("This week has not started yet.")
        lines = timesheet_repo.list_lines(db, timesheet_id=sheet.id)
        totals, overtime = _day_totals(lines), _day_totals(lines, overtime=True)

        problems: dict[date, set[str]] = {}
        for ln in lines:
            if ln.status == LineStatus.SUGGESTED.value and "did_you_attend" in (ln.flags or []):
                problems.setdefault(ln.day, set()).add("unanswered_meeting")
        # After the sheet lock, so leave approved at this moment is either in this read or finds a submitted sheet.
        leave_contract.lock_time_off(db, user_id=actor.id)
        time_off = _time_off(db, actor, sheet)
        leave_changed = self._leave_changed_days(db, actor, sheet, lines, time_off)
        for day, cap in week_limits(actor.weekly_capacity_hours, sheet.week_start, time_off).items():
            total = totals.get(day, Decimal(0))
            if total > cap:
                problems.setdefault(day, set()).add("over_cap")
            elif total < cap and not payload.acknowledge_under_cap:
                problems.setdefault(day, set()).add("unassigned")
            if extra := overtime.get(day):  # checked again: leave or suggestions may have come after the line
                limit = _overtime_day_limit(day, cap, time_off)
                if not limit:
                    problems.setdefault(day, set()).add("overtime_on_leave")
                elif total + extra > limit:
                    problems.setdefault(day, set()).add("over_total")

        limits = _variance_setting(db)
        planned = [p for p in _project_hours(db, sheet, lines) if p.allocated_hours is not None]
        over = [p for p in planned if _needs_reason(Decimal(p.allocated_hours), Decimal(p.actual_hours), limits)]
        missing = [p for p in over if not payload.variance_reasons.get(p.project_id)]
        if problems or missing or leave_changed:
            messages = []
            if leave_changed:
                messages.append(f"Leave or a holiday changed {', '.join(d.isoformat() for d in sorted(leave_changed))}. "
                                "Reload the week and check it before submitting.")
            if problems:
                messages.append("Fix the flagged days before submitting: answer every 'did you attend?' line, "
                                "keep each day within its cap, and place Unassigned hours "
                                "(or acknowledge a short day).")
            flags = set().union(*problems.values())
            if "overtime_on_leave" in flags:
                messages.append("Remove the overtime on a full day of approved leave.")
            if "over_total" in flags:
                messages.append(f"Keep normal hours plus overtime within {MAX_DAY_HOURS}h a day, less any leave.")
            if missing:
                messages.append("Give a reason for each project whose hours differ from its allocation.")
            for day in leave_changed:
                problems.setdefault(day, set()).add("leave_changed")
            raise _unprocessable({
                "message": " ".join(messages),
                "days": [{"day": d.isoformat(), "flags": sorted(f)} for d, f in sorted(problems.items())],
                "projects": [{"project_id": p.project_id, "name": p.name, "allocated": p.allocated_hours,
                              "actual": p.actual_hours} for p in missing],
            })

        final_approver_id = identity_contract.final_approver_id(db, actor)
        if final_approver_id is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="No one can approve this timesheet: you have no manager on record.")
        steps = []
        project_ids = {ln.project_id for ln in lines
                       if ln.project_id and ln.status != LineStatus.REMOVED.value and ln.hours > 0}
        reasons = {p.project_id: payload.variance_reasons[p.project_id] for p in over}
        project_ids |= reasons.keys()  # with no hours logged, its PM still has to see why
        for project_id in sorted(project_ids):
            project = projects_contract.get_project_summary(db, project_id)
            if project and project.project_manager_id != actor.id:  # a PM's own group goes to the final step
                steps.append(GroupApproval(timesheet_id=sheet.id, project_id=project_id,
                                           approver_user_id=project.project_manager_id))
        final = GroupApproval(timesheet_id=sheet.id, project_id=None, approver_user_id=final_approver_id)
        for step in (*steps, final):
            timesheet_repo.add(db, step)
        timesheet_repo.delete_variance_reasons(db, timesheet_id=sheet.id)
        for p in planned:
            timesheet_repo.add(db, VarianceReason(
                timesheet_id=sheet.id, project_id=p.project_id, allocated_hours=Decimal(p.allocated_hours),
                reason=reasons.get(p.project_id, "")))
        timesheet_repo.delete_leave_entries(db, timesheet_id=sheet.id)
        for o in time_off:
            timesheet_repo.add(db, LeaveEntry(
                timesheet_id=sheet.id, day=o.day, kind=o.kind, hours=o.hours, start_time=o.start, end_time=o.end,
                leave_request_id=o.leave_request_id))

        sheet.status, sheet.submitted_at, sheet.return_reason = TimesheetStatus.SUBMITTED.value, _utcnow(), ""
        self._audit(db, actor, ctx, "timesheet.submitted", sheet,
                    f"Submitted the timesheet for the week of {sheet.week_start.isoformat()}", {
            "timesheet_id": sheet.id, "week_start": sheet.week_start.isoformat(),
            "acknowledge_under_cap": payload.acknowledge_under_cap,
        })
        db.commit()
        awaiting: dict[str, str] = {}  # one notification per approver who can act now
        for step in steps or [final]:
            awaiting.setdefault(step.approver_user_id, step.id)
        _publish(db, "timesheets.submitted", sheet, approvals=awaiting)
        return self._serialize(db, actor, sheet, time_off)

    # ---------- Variance limits (US33) ----------

    def _require_hr(
        self, db: Session, actor_user_id: str, ctx: RequestContext,
        detail: str = "Only HR may view or change the variance limits.",
    ) -> UserSummaryDTO:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_hr:
            self._deny(db, actor, ctx, detail)
        return actor

    def get_variance_settings(self, db: Session, actor_user_id: str, ctx: RequestContext) -> VarianceSettings:
        self._require_hr(db, actor_user_id, ctx)
        setting = _variance_setting(db)
        return VarianceSettings(hours=setting.hours, percent=setting.percent)

    def update_variance_settings(
        self, db: Session, actor_user_id: str, payload: VarianceSettings, ctx: RequestContext
    ) -> VarianceSettings:
        actor = self._require_hr(db, actor_user_id, ctx)
        setting = _variance_setting(db, for_update=True)
        old = VarianceSettings(hours=setting.hours, percent=setting.percent)
        if payload != old:
            setting.hours, setting.percent = Decimal(payload.hours), payload.percent
            try:
                timesheet_repo.add(db, setting)
                db.flush()
            except IntegrityError:  # two first saves at once: there was no row to lock yet
                db.rollback()
                raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                    detail="Someone else just changed the limits. Reload and try again.")
            identity_contract.record_audit_log(
                db,
                event_type="settings.variance_changed",
                status="success",
                detail=f"Variance limits changed from {old.hours:g}h or {old.percent}% "
                       f"to {payload.hours:g}h or {payload.percent}%",
                actor_user_id=actor.id,
                actor_email=actor.email,
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                metadata_json={"old": old.model_dump(), "new": payload.model_dump()},
            )
            db.commit()
        return payload

    # ---------- Approvals (US10) ----------

    def list_approvals(self, db: Session, actor_user_id: str, status_filter: str = "pending") -> list[ApprovalOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if status_filter == "approved":  # the final approver's history; Leadership sees every approved sheet
            steps = timesheet_repo.list_approved_finals(db, approver_user_id=None if actor.is_leadership else actor.id)
            return [self._approval_out(db, step) for step in steps]
        items = []
        for step in timesheet_repo.list_pending_for_approver(db, approver_user_id=actor.id):
            if step.project_id is None and _pm_pending(timesheet_repo.list_approvals(db, timesheet_id=step.timesheet_id)):
                continue  # the sector manager sees the sheet once every PM has approved
            items.append(self._approval_out(db, step))
        return sorted(items, key=lambda i: (i.week_start, i.employee_name))

    def _approval_out(self, db: Session, step: GroupApproval) -> ApprovalOut:
        sheet = timesheet_repo.get(db, step.timesheet_id)
        employee = identity_contract.get_user_summary(db, sheet.user_id)
        lines = [ln for ln in timesheet_repo.list_lines(db, timesheet_id=sheet.id)
                 if ln.status != LineStatus.REMOVED.value
                 and (step.project_id is None or ln.project_id == step.project_id)]
        groups = [
            ApprovalGroupOut(project_id=p, name=name, **_week_hours(group_lines), lines=[
                ApprovalLineOut(day=ln.day, type=ln.type, hours=float(ln.hours), source_label=_source_label(ln),
                                note=ln.note, flags=list(ln.flags or []), overtime=_is_overtime(ln))
                for ln in group_lines
            ])
            for p, name, group_lines in _grouped(db, lines) if group_lines
        ]
        return ApprovalOut(
            id=step.id,
            timesheet_id=sheet.id,
            stage="final" if step.project_id is None else "project",
            user_id=sheet.user_id,
            employee_name=employee.full_name if employee else "Unknown employee",
            week_start=sheet.week_start,
            status=TimesheetStatus(sheet.status),
            submitted_at=sheet.submitted_at,
            groups=groups,
            allocations=[p for p in _project_hours(db, sheet, lines)
                         if step.project_id is None or p.project_id == step.project_id],
            time_off=_time_off_out(_saved_time_off(db, sheet)),
        )

    def _actionable_step(
        self, db: Session, actor: UserSummaryDTO, approval_id: str, ctx: RequestContext
    ) -> tuple[GroupApproval, list[GroupApproval], Timesheet]:
        step = timesheet_repo.get_approval(db, approval_id)
        if step is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found.")
        # Lock the sheet first so two decisions on it run one after the other; the steps are re-read under the lock.
        sheet = timesheet_repo.get(db, step.timesheet_id, for_update=True)
        steps = timesheet_repo.list_approvals(db, timesheet_id=step.timesheet_id)
        if step.approver_user_id != actor.id:
            self._deny(db, actor, ctx, "Only the assigned approver may decide this step.",
                       metadata={"approval_id": approval_id, "timesheet_id": step.timesheet_id})
        if step.decision != ApprovalDecision.PENDING.value:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=f"This approval step is already {step.decision}.")
        if step.project_id is None and _pm_pending(steps):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="Every project manager must approve before the final approval.")
        return step, steps, sheet

    def _decision_out(self, step: GroupApproval, sheet: Timesheet) -> ApprovalDecisionOut:
        return ApprovalDecisionOut(id=step.id, decision=step.decision, timesheet_id=sheet.id,
                                   timesheet_status=TimesheetStatus(sheet.status))

    def approve(self, db: Session, actor_user_id: str, approval_id: str, ctx: RequestContext) -> ApprovalDecisionOut:
        actor = self._get_actor_summary(db, actor_user_id)
        step, steps, sheet = self._actionable_step(db, actor, approval_id, ctx)
        step.decision, step.decided_at = ApprovalDecision.APPROVED.value, _utcnow()
        meta = {"timesheet_id": sheet.id, "approval_id": step.id, "project_id": step.project_id}

        if step.project_id is None:
            sheet.status = TimesheetStatus.APPROVED.value  # locked: no longer editable
            self._audit(db, actor, ctx, "timesheet.approved", sheet,
                        f"Final approval of the timesheet for the week of {sheet.week_start.isoformat()}", meta)
            db.commit()
            _publish(db, "timesheets.approved", sheet, approval_id=step.id)
            return self._decision_out(step, sheet)

        self._audit(db, actor, ctx, "timesheet.group_approved", sheet,
                    f"Approved the {_group_label(db, step.project_id)} hours of the timesheet for the week of "
                    f"{sheet.week_start.isoformat()}", meta)
        all_pms_done = not _pm_pending(steps)
        if all_pms_done:
            sheet.status = TimesheetStatus.PM_APPROVED.value
        db.commit()
        if all_pms_done:
            final = next(s for s in steps if s.project_id is None and s.decision == ApprovalDecision.PENDING.value)
            _publish(db, "timesheets.pm_approved", sheet, approvals={final.approver_user_id: final.id})
        return self._decision_out(step, sheet)

    def return_sheet(
        self, db: Session, actor_user_id: str, approval_id: str, payload: ReturnRequest, ctx: RequestContext
    ) -> ApprovalDecisionOut:
        actor = self._get_actor_summary(db, actor_user_id)
        step, steps, sheet = self._actionable_step(db, actor, approval_id, ctx)
        reason = payload.reason.strip()
        if not reason:
            raise _unprocessable("A reason is required to return a timesheet.")

        _send_back(sheet, steps, reason)
        step.decision, step.note, step.decided_at = ApprovalDecision.RETURNED.value, reason, _utcnow()
        self._audit(db, actor, ctx, "timesheet.returned", sheet,
                    f"Returned the timesheet for the week of {sheet.week_start.isoformat()}"
                    f"{'' if step.project_id is None else ' from the ' + _group_label(db, step.project_id) + ' step'}: {reason}", {
            "timesheet_id": sheet.id, "approval_id": step.id, "project_id": step.project_id, "reason": reason,
        })
        db.commit()
        _publish(db, "timesheets.returned", sheet, approval_id=step.id, reason=reason)
        return self._decision_out(step, sheet)

    def reopen(
        self, db: Session, actor_user_id: str, timesheet_id: str, payload: ReturnRequest, ctx: RequestContext
    ) -> ApprovalDecisionOut:
        """An approved sheet goes back to the employee as returned; resubmission starts a fresh chain (US10)."""
        actor = self._get_actor_summary(db, actor_user_id)
        sheet = timesheet_repo.get(db, timesheet_id, for_update=True)
        if sheet is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        steps = timesheet_repo.list_approvals(db, timesheet_id=sheet.id)
        # The live final step (pending before approval), so its approver gets 409 rather than 403 on an unapproved sheet.
        final = next((s for s in steps if s.project_id is None and s.decision in (
            ApprovalDecision.APPROVED.value, ApprovalDecision.PENDING.value)), None)
        if sheet.user_id == actor.id or not (actor.is_leadership or (final and final.approver_user_id == actor.id)):
            self._deny(db, actor, ctx, "Only the final approver or Leadership may reopen someone's approved timesheet.",
                       metadata={"timesheet_id": sheet.id})
        if sheet.status != TimesheetStatus.APPROVED.value or final is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=f"Only an approved timesheet can be reopened; this one is {sheet.status}.")
        reason = payload.reason.strip()
        if not reason:
            raise _unprocessable("A reason is required to reopen a timesheet.")

        _send_back(sheet, steps, reason)
        self._audit(db, actor, ctx, "timesheet.reopened", sheet,
                    f"Reopened the approved timesheet for the week of {sheet.week_start.isoformat()}: {reason}",
                    {"timesheet_id": sheet.id, "approval_id": final.id, "reason": reason})
        db.commit()
        # The final step's id is new on every approval, so a second reopen of the same week still notifies.
        _publish(db, "timesheets.reopened", sheet, approval_id=final.id, reason=reason)
        # not the sheet: an approver never gets evidence ids
        return ApprovalDecisionOut(id=final.id, decision="reopened", timesheet_id=sheet.id,
                                   timesheet_status=TimesheetStatus(sheet.status))

    # ---------- HR corrections of leave (US12) ----------

    def list_leave_corrections(
        self, db: Session, actor_user_id: str, ctx: RequestContext
    ) -> list[LeaveCorrectionNeededOut]:
        """Calculated from the records every time, so it also shows what a lost notification did not (D8)."""
        actor = self._require_hr(db, actor_user_id, ctx, "Only HR may view leave corrections.")
        # shortcut: reads all approved leave and locked sheets; limit it to recent weeks once that gets slow.
        sheets = {(s.user_id, s.week_start): s for s in timesheet_repo.list_all_locked(db)}
        saved = set(timesheet_repo.list_leave_entry_days(db))
        result = []
        for leave in leave_contract.list_approved(db):
            if leave.user_id == actor.id:
                continue  # another HR team member has to correct it
            suspect = {
                sheet.week_start: sheet for d in leave.days
                if (sheet := sheets.get((leave.user_id, week_of(d))))
                and saved.isdisjoint({(sheet.id, d, leave.request_id), (sheet.id, d, None)})
            }
            if not suspect:
                continue
            employee = identity_contract.get_user_summary(db, leave.user_id)
            weeks = [LeaveWeekHoursOut(week_start=start, hours=hours) for start, sheet in sorted(suspect.items())
                     if (hours := _missing_leave(db, employee, sheet, leave.request_id))]
            if weeks:
                result.append(LeaveCorrectionNeededOut(
                    leave_request_id=leave.request_id, user_id=employee.id, user_name=employee.full_name, weeks=weeks))
        return sorted(result, key=lambda r: (r.weeks[0].week_start, r.user_name))

    def correct_leave(
        self, db: Session, actor_user_id: str, payload: LeaveCorrectionRequest, ctx: RequestContext, *, today: date
    ) -> LeaveCorrectionOut:
        """One transaction: the leave changes and every sheet that no longer matches it goes back, or nothing does."""
        actor = self._require_hr(db, actor_user_id, ctx, "Only HR may correct leave.")
        leave = leave_contract.get_period(db, payload.leave_request_id)
        if leave is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leave request not found.")
        if leave.user_id == actor.id:
            self._deny(db, actor, ctx, "Another HR team member must correct your leave.",
                       metadata={"leave_request_id": leave.request_id})

        # Sheets first, then the account and the request: the order submission uses. Open sheets too, or one could
        # be submitted with the old leave after we looked.
        held = timesheet_repo.lock_weeks(db, user_id=leave.user_id, start=week_of(leave.start), end=leave.end)
        leave = leave_contract.lock_approved(db, leave.request_id)
        locked = timesheet_repo.list_locked(db, user_id=leave.user_id, start=week_of(leave.start), end=leave.end)
        if {s.id for s in locked} - {s.id for s in held}:  # opened and submitted while we waited for the account
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="A timesheet was submitted at the same moment. Please try again.")

        if payload.action != "return_sheets":
            if min(leave.days) > today and not _in_locked_week(db, leave.user_id, leave.days):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This leave has not started and is in no submitted week. Once the employee has asked to "
                           "cancel it on the Leave page, the approver has to decide. If the employee has no active "
                           "manager, one must be assigned first.")

        employee = identity_contract.get_user_summary(db, leave.user_id)
        returned, by_manager = [], defaultdict(list)
        if payload.action != "return_sheets":
            open_weeks = sorted({week_of(d) for d in leave.days} - {s.week_start for s in locked})
            leave_hours = lambda week: sum(
                (o.hours for o in _live_time_off(db, employee, week) if o.leave_request_id == leave.request_id), Decimal(0))
            before = {week: leave_hours(week) for week in open_weeks}
            leave = leave_contract.correct(
                db, actor, leave.request_id, ctx, reason=payload.reason,
                remove_days=set(payload.days) if payload.action == "remove_days" else None)
            for week in open_weeks:
                if not (change := before[week] - leave_hours(week)):
                    continue
                for manager_id in projects_contract.list_planning_manager_ids(
                        db, week_start=week, user_id=employee.id):
                    by_manager[manager_id].append(
                        {"week_start": week.isoformat(), "work_hours_change": float(change), "returned": False})
        for sheet in locked:
            missing = _missing_leave(db, employee, sheet, leave.request_id)
            removed = _removed_leave(db, sheet, leave)
            if not (missing or removed):
                continue
            steps = timesheet_repo.list_approvals(db, timesheet_id=sheet.id)
            managers = {s.approver_user_id for s in steps if s.project_id is not None and s.decision in (
                ApprovalDecision.PENDING.value, ApprovalDecision.APPROVED.value)}
            _send_back(sheet, steps, payload.reason)
            # HR's reason may be personal, so it stays on the sheet and the leave and out of the audit log.
            self._audit(db, actor, ctx, "timesheet.returned", sheet,
                        f"HR returned the timesheet for the week of {sheet.week_start.isoformat()} to correct leave",
                        {"timesheet_id": sheet.id, "leave_request_id": leave.request_id})
            returned.append(sheet.week_start)
            for manager_id in managers:
                by_manager[manager_id].append(
                    {"week_start": sheet.week_start.isoformat(), "work_hours_change": float(removed - missing),
                     "returned": True})
        if payload.action == "return_sheets" and not returned:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="No submitted timesheet lacks this leave, so there is nothing to return.")
        db.commit()
        event_bus.publish(DomainEvent("timesheets.leave_corrected", db=db, payload={
            "correction_id": str(uuid4()),  # one request can be corrected more than once
            "action": payload.action, "user_id": employee.id, "user_name": employee.full_name,
            "start_date": leave.start.isoformat(), "end_date": leave.end.isoformat(),
            "removed_days": sorted({d.isoformat() for d in payload.days}),
            "returned_weeks": [w.isoformat() for w in returned], "weeks_by_manager": dict(by_manager)}))
        return LeaveCorrectionOut(
            leave_request_id=leave.request_id, action=payload.action, returned_weeks=returned)


timesheet_service = TimesheetService()


def _tell_final_approver(db: Session, sheets: list[Timesheet]) -> None:
    """After steps moved: the final approver hears about each sheet that now waits for them (notify() dedupes)."""
    for sheet in sheets:
        steps = timesheet_repo.list_approvals(db, timesheet_id=sheet.id)
        final = next((s for s in steps if s.project_id is None and s.decision == ApprovalDecision.PENDING.value), None)
        if final and not _pm_pending(steps):
            _publish(db, "timesheets.pm_approved", sheet, approvals={final.approver_user_id: final.id})


def _on_pm_reassigned(e: DomainEvent) -> None:
    """projects.pm_reassigned: the new PM takes over the project's undecided steps."""
    skipped = []
    for step in timesheet_repo.list_pending_for_approver(e.db, approver_user_id=e.payload["old_pm_id"]):
        if step.project_id == e.payload["project_id"]:
            sheet = timesheet_repo.get(e.db, step.timesheet_id)
            if sheet.user_id == e.payload["new_pm_id"]:
                step.decision = ApprovalDecision.SUPERSEDED.value  # own hours go to the final step, as in submit
                skipped.append(sheet)
            else:
                step.approver_user_id = e.payload["new_pm_id"]
    e.db.commit()
    _tell_final_approver(e.db, skipped)


def _on_user_deactivated(e: DomainEvent) -> None:
    """identity.user_deactivated: final steps move on, or the sheets could never be decided. PM steps follow Change PM."""
    moved = []
    for step in timesheet_repo.list_pending_for_approver(e.db, approver_user_id=e.payload["user_id"]):
        if step.project_id is None:
            sheet = timesheet_repo.get(e.db, step.timesheet_id)
            employee = identity_contract.get_user_summary(e.db, sheet.user_id)
            step.approver_user_id = identity_contract.final_approver_id(e.db, employee) or step.approver_user_id
            moved.append(sheet)
    e.db.commit()
    _tell_final_approver(e.db, moved)


def _on_leave_approved(e: DomainEvent) -> None:
    """leave.approved: weeks already submitted without this leave stay as they are, so HR has to correct them (US07)."""
    request_id, user_id = e.payload["request_id"], e.payload["user_id"]
    start, end = date.fromisoformat(e.payload["start_date"]), date.fromisoformat(e.payload["end_date"])
    employee, weeks = identity_contract.get_user_summary(e.db, user_id), []
    for sheet in timesheet_repo.list_locked(e.db, user_id=user_id, start=start - timedelta(days=6), end=end):
        # 0 when it was submitted just after the approval, with this leave in it
        if hours := _missing_leave(e.db, employee, sheet, request_id):
            weeks.append({"week_start": sheet.week_start.isoformat(), "hours": float(hours)})
    if weeks:
        event_bus.publish(DomainEvent("timesheets.leave_correction_needed", db=e.db, payload={
            "request_id": request_id, "user_id": user_id, "user_name": e.payload["user_name"], "weeks": weeks}))


leave_contract.register_week_guard(_in_locked_week)
# Module import runs once per process, so this never doubles up (never subscribe in create_app()).
event_bus.subscribe("projects.pm_reassigned", _on_pm_reassigned)
event_bus.subscribe("identity.user_deactivated", _on_user_deactivated)
event_bus.subscribe("leave.approved", _on_leave_approved)
