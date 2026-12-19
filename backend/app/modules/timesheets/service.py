from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.integrations.contracts import integrations_contract
from app.modules.projects.contracts import ProjectSummaryDTO, projects_contract
from app.modules.timesheets.grouping import (
    QUARTER,
    business_today,
    day_cap_hours,
    group_logs_and_calculate_duration,
    weekly_cap_hours,
)
from app.modules.timesheets.models import (
    EntrySource,
    SliceStatus,
    Timesheet,
    TimesheetApprovalSlice,
    TimesheetEntry,
    TimesheetStatus,
)
from app.modules.timesheets.repository import timesheet_repo
from app.modules.timesheets.schemas import (
    ApprovalDecisionRequest,
    ApprovalSliceDetailOut,
    ApprovalSliceSummaryOut,
    TimesheetEntryCreate,
    TimesheetEntryOut,
    TimesheetEntryUpdate,
    TimesheetOut,
    TimesheetPolicyOut,
    TimesheetPolicyUpdate,
    TimesheetProjectOptionOut,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _today_local() -> date:
    return business_today()


def _to_decimal_hours(hours: float) -> Decimal | None:
    try:
        dec = Decimal(str(hours))
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return dec


def _is_quarter_step(dec: Decimal) -> bool:
    return dec > 0 and (dec % QUARTER == 0)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _monday_of(target_date: date) -> date:
    return target_date - timedelta(days=target_date.weekday())


class TimesheetService:
    """
    Pre-filled Weekly Timesheets & Split Approval Routing:
    - Cross-references Jira + GitHub logs by content & timestamps into singular task entries
    - Includes completed Surge Google Calendar events (only after ended_at <= now)
    - Groups entries by Project + Internal/Non-Project
    - Validates entries on submit (returning per-entry errors to highlight in UI)
    - Splits valid submissions into per-PM (project-only) and Sector Manager (internal) / Leadership slices
    - Restricts approvals strictly to PMs, Managers, and Leadership
    """

    def _require_actor(self, db: Session, user_id: str) -> UserSummaryDTO:
        actor = identity_contract.get_user_summary(db, user_id)
        if actor is None or not actor.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or not found.",
            )
        return actor

    def _can_approve_role(self, actor: UserSummaryDTO) -> bool:
        return actor.role in ("project_manager", "manager", "leadership")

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

    # ---------- Serialization Helpers ----------

    def _serialize_entry(
        self,
        entry: TimesheetEntry,
        project_map: dict[str, ProjectSummaryDTO],
        slice_map: dict[str, TimesheetApprovalSlice],
        *,
        hide_titles: bool = False,
    ) -> TimesheetEntryOut:
        proj = project_map.get(entry.project_id) if entry.project_id else None
        sl = slice_map.get(entry.approval_slice_id) if entry.approval_slice_id else None
        slice_status = SliceStatus(sl.status) if sl else None
        locked = slice_status in (SliceStatus.APPROVED, SliceStatus.PENDING)
        return TimesheetEntryOut(
            id=entry.id,
            timesheet_id=entry.timesheet_id,
            entry_date=entry.entry_date,
            project_id=entry.project_id,
            project_code=proj.code if proj else "",
            project_name=proj.name if proj else "Internal / Non-Project",
            task_key="" if hide_titles else (entry.task_key or ""),
            title="Activity details hidden by employee privacy" if hide_titles else entry.title,
            notes="" if hide_titles else (entry.notes or ""),
            hours=round(float(entry.hours), 2),
            source=EntrySource(entry.source),
            is_suggested=bool(entry.is_suggested),
            user_edited=bool(entry.user_edited),
            evidence_json=[] if hide_titles else list(entry.evidence_json or []),
            approval_slice_id=entry.approval_slice_id,
            slice_status=slice_status,
            locked=locked,
        )

    def _serialize_timesheet(
        self,
        db: Session,
        sheet: Timesheet,
        *,
        warnings: list[str] | None = None,
    ) -> TimesheetOut:
        owner = identity_contract.get_user_summary(db, sheet.user_id)
        privacy = identity_contract.get_privacy_flags(db, sheet.user_id)
        user_projects = projects_contract.list_user_projects(db, sheet.user_id)
        all_projects = projects_contract.list_active_projects(db)
        project_map = {p.id: p for p in all_projects}
        slice_map = {sl.id: sl for sl in sheet.slices}

        entries_out = [
            self._serialize_entry(e, project_map, slice_map)
            for e in sorted(
                sheet.entries,
                key=lambda x: (x.project_id or "~", x.entry_date, x.created_at),
            )
        ]

        slices_out: list[ApprovalSliceSummaryOut] = []
        for sl in sorted(sheet.slices, key=lambda s: (s.scope_type, s.project_code)):
            approver = (
                identity_contract.get_user_summary(db, sl.approver_user_id)
                if sl.approver_user_id
                else None
            )
            decider = (
                identity_contract.get_user_summary(db, sl.decided_by_user_id)
                if sl.decided_by_user_id
                else None
            )
            approver_label = (
                approver.full_name
                if approver
                else ("Leadership Team" if sl.approver_role == "leadership" else "Department Manager")
            )
            slices_out.append(
                ApprovalSliceSummaryOut(
                    id=sl.id,
                    scope_type=sl.scope_type,
                    project_id=sl.project_id,
                    project_code=sl.project_code,
                    project_name=sl.project_name or "Internal / Non-Project",
                    approver_user_id=sl.approver_user_id,
                    approver_name=approver_label,
                    approver_role=sl.approver_role,
                    status=SliceStatus(sl.status),
                    total_hours=round(float(sl.total_hours), 2),
                    decision_note=sl.decision_note or "",
                    decided_by_name=decider.full_name if decider else None,
                    decided_at=_as_utc(sl.decided_at),
                )
            )

        today = _today_local()
        current_monday = _monday_of(today)
        is_current_week = sheet.week_start_date == current_monday
        policy = timesheet_repo.get_or_create_policy(
            db, default_friday_only=get_settings().timesheet_friday_only_submission
        )
        is_friday = today.weekday() == 4
        can_submit_today = (not policy.friday_only_submission) or is_friday
        submission_blocked_reason = (
            ""
            if can_submit_today
            else "Weekly timesheets can only be submitted on Fridays."
        )

        total_hours = round(sum(e.hours for e in entries_out), 2)
        weekly_cap = owner.weekly_capacity_hours if owner else 40.0
        combined_warnings = list(warnings or [])
        if sheet.status in (TimesheetStatus.DRAFT.value, TimesheetStatus.CHANGES_REQUESTED.value) and entries_out:
            week_cap_dec = weekly_cap_hours(weekly_cap)
            logged_dec = sum(
                (_to_decimal_hours(e.hours) or Decimal(0)) for e in entries_out
            )
            remaining_week = week_cap_dec - logged_dec
            if remaining_week > 0:
                combined_warnings.append(
                    f"Remaining weekly capacity: {float(remaining_week):g}h of {float(week_cap_dec):g}h."
                )

        return TimesheetOut(
            id=sheet.id,
            user_id=sheet.user_id,
            employee_name=owner.full_name if owner else "Employee",
            employee_email=owner.email if owner else "",
            department_name=owner.department_name if owner else "",
            weekly_capacity_hours=weekly_cap,
            week_start_date=sheet.week_start_date,
            week_end_date=sheet.week_end_date,
            status=TimesheetStatus(sheet.status),
            total_hours=total_hours,
            suggestions_enabled=privacy.timesheet_suggestions_enabled,
            warnings=combined_warnings,
            available_projects=[
                TimesheetProjectOptionOut(
                    id=p.id,
                    code=p.code,
                    name=p.name,
                    github_repo=p.github_repo,
                    project_manager_name=p.project_manager_name,
                    pm_detected=p.pm_detected,
                )
                for p in user_projects
            ],
            entries=entries_out,
            slices=slices_out,
            submitted_at=_as_utc(sheet.submitted_at),
            updated_at=_as_utc(sheet.updated_at) or _utcnow(),
            is_current_week=is_current_week,
            friday_only_submission=bool(policy.friday_only_submission),
            can_submit_today=can_submit_today,
            submission_blocked_reason=submission_blocked_reason,
        )

    # ---------- Submission Policy (Fridays-Only Toggle for IT / Leadership) ----------

    def get_policy(self, db: Session) -> TimesheetPolicyOut:
        policy = timesheet_repo.get_or_create_policy(
            db, default_friday_only=get_settings().timesheet_friday_only_submission
        )
        db.commit()
        is_friday = _today_local().weekday() == 4
        return TimesheetPolicyOut(
            friday_only_submission=bool(policy.friday_only_submission),
            is_friday_today=is_friday,
            can_submit_today=(not policy.friday_only_submission) or is_friday,
            updated_at=_as_utc(policy.updated_at) or _utcnow(),
        )

    def update_policy(
        self,
        db: Session,
        actor_user_id: str,
        payload: TimesheetPolicyUpdate,
        ctx: RequestContext,
    ) -> TimesheetPolicyOut:
        actor = self._require_actor(db, actor_user_id)
        if not (actor.is_it or actor.is_leadership):
            self._deny(
                db,
                actor,
                ctx,
                "Only IT and Leadership may update timesheet submission schedule settings.",
            )
        policy = timesheet_repo.get_or_create_policy(
            db, default_friday_only=get_settings().timesheet_friday_only_submission
        )
        policy.friday_only_submission = bool(payload.friday_only_submission)
        policy.updated_by_user_id = actor.id
        policy.updated_at = _utcnow()
        identity_contract.record_audit_log(
            db,
            event_type="timesheet.policy_updated",
            status="success",
            detail=(
                f"{actor.full_name} set Friday-only timesheet submission to "
                f"{'enabled' if policy.friday_only_submission else 'disabled'}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"friday_only_submission": policy.friday_only_submission},
        )
        db.commit()
        is_friday = _today_local().weekday() == 4
        return TimesheetPolicyOut(
            friday_only_submission=bool(policy.friday_only_submission),
            is_friday_today=is_friday,
            can_submit_today=(not policy.friday_only_submission) or is_friday,
            updated_at=_as_utc(policy.updated_at) or _utcnow(),
        )

    # ---------- Pre-fill Suggestions (`fetchActivityLogs` -> `groupLogsAndCalculateDuration` -> `saveSuggestedEntries`) ----------

    def _sync_suggestions_into_draft(
        self,
        db: Session,
        sheet: Timesheet,
    ) -> list[str]:
        privacy = identity_contract.get_privacy_flags(db, sheet.user_id)
        if not privacy.timesheet_suggestions_enabled:
            # Remove untouched auto-suggested draft rows if user turned suggestions off
            for entry in list(sheet.entries):
                if entry.is_suggested and not entry.user_edited and entry.approval_slice_id is None:
                    db.delete(entry)
            db.flush()
            return []

        owner = identity_contract.get_user_summary(db, sheet.user_id)
        weekly_cap = owner.weekly_capacity_hours if owner else 40.0
        user_projects = projects_contract.list_user_projects(db, sheet.user_id)
        allowed_jira_keys = [p.code for p in user_projects] if user_projects else None
        allowed_repos = [p.github_repo for p in user_projects if p.github_repo]

        # Look back 7 days so a Jira "In Progress" window opened in the prior week still covers Monday+
        fetch_res = integrations_contract.fetch_user_activity_logs(
            db,
            user_id=sheet.user_id,
            start_date=sheet.week_start_date - timedelta(days=7),
            end_date=sheet.week_end_date,
            allowed_jira_project_keys=allowed_jira_keys,
            allowed_github_repos=allowed_repos,
        )

        slice_status_by_id = {sl.id: sl.status for sl in sheet.slices}
        reserved_hours_by_day: dict[date, Decimal] = defaultdict(lambda: Decimal(0))
        for existing in sheet.entries:
            is_locked = bool(
                existing.approval_slice_id
                and slice_status_by_id.get(existing.approval_slice_id)
                in (SliceStatus.PENDING.value, SliceStatus.APPROVED.value)
            )
            if (not existing.is_suggested) or existing.user_edited or is_locked:
                dec = _to_decimal_hours(existing.hours)
                if dec is not None and dec > 0:
                    reserved_hours_by_day[existing.entry_date] += dec

        # Only match against projects the user is actively assigned to (or manages)
        # so auto-suggested entries never reference unassigned projects.
        today = _today_local()
        suggested = group_logs_and_calculate_duration(
            fetch_res.logs,
            user_projects,
            week_start=sheet.week_start_date,
            week_end=sheet.week_end_date,
            weekly_capacity_hours=weekly_cap,
            now=_utcnow() if sheet.week_end_date >= today else None,
            reserved_hours_by_day=dict(reserved_hours_by_day),
        )

        new_fingerprints = {item.fingerprint for item in suggested}
        existing_by_fp = {
            e.fingerprint: e for e in sheet.entries if e.fingerprint
        }

        # Prune stale untouched suggested entries whose fingerprint is no longer produced
        # (e.g. grouping interval changed, worktool source toggled off, or calendar event removed)
        for existing in list(sheet.entries):
            if not existing.is_suggested or existing.user_edited:
                continue
            if (
                existing.approval_slice_id
                and slice_status_by_id.get(existing.approval_slice_id)
                in (SliceStatus.PENDING.value, SliceStatus.APPROVED.value)
            ):
                continue
            if existing.fingerprint not in new_fingerprints:
                db.delete(existing)
                if existing.fingerprint in existing_by_fp:
                    del existing_by_fp[existing.fingerprint]

        for item in suggested:
            existing = existing_by_fp.get(item.fingerprint)
            if existing is not None:
                # Never overwrite user-edited entries or entries locked in a submitted/approved slice
                if existing.user_edited:
                    continue
                if (
                    existing.approval_slice_id
                    and slice_status_by_id.get(existing.approval_slice_id)
                    in (SliceStatus.PENDING.value, SliceStatus.APPROVED.value)
                ):
                    continue
                existing.entry_date = item.entry_date
                existing.project_id = item.project_id
                existing.task_key = item.task_key
                existing.title = item.title
                existing.notes = item.notes
                existing.hours = item.hours
                existing.source = item.source.value
                existing.evidence_json = item.evidence
            else:
                db.add(
                    TimesheetEntry(
                        timesheet_id=sheet.id,
                        entry_date=item.entry_date,
                        project_id=item.project_id,
                        task_key=item.task_key,
                        title=item.title,
                        notes=item.notes,
                        hours=item.hours,
                        source=item.source.value,
                        is_suggested=True,
                        user_edited=False,
                        fingerprint=item.fingerprint,
                        evidence_json=item.evidence,
                    )
                )

        db.flush()
        return list(fetch_res.warnings)

    # ---------- Load Draft & Refresh Suggestions ----------

    def load_or_create_draft(
        self,
        db: Session,
        actor_user_id: str,
        *,
        week_start: date | None = None,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        monday = _monday_of(week_start or _today_local())
        sunday = monday + timedelta(days=6)

        sheet = timesheet_repo.get_timesheet_for_user_week(db, actor.id, monday)
        warnings: list[str] = []
        created = False
        if sheet is None:
            sheet = Timesheet(
                user_id=actor.id,
                week_start_date=monday,
                week_end_date=sunday,
                status=TimesheetStatus.DRAFT.value,
            )
            db.add(sheet)
            db.flush()
            created = True

        # Auto-populate suggestions on fresh/empty draft when enabled
        if created or (sheet.status == TimesheetStatus.DRAFT.value and len(sheet.entries) == 0):
            warnings = self._sync_suggestions_into_draft(db, sheet)

        db.commit()
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        return self._serialize_timesheet(db, reloaded, warnings=warnings)

    def refresh_suggestions(
        self,
        db: Session,
        actor_user_id: str,
        timesheet_id: str,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        sheet = timesheet_repo.get_timesheet_by_id(db, timesheet_id)
        if sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        if sheet.status == TimesheetStatus.APPROVED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Approved timesheets cannot be modified.",
            )

        warnings = self._sync_suggestions_into_draft(db, sheet)
        db.commit()
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        return self._serialize_timesheet(db, reloaded, warnings=warnings)

    # ---------- Edit Loop: Add, Update, Delete Entries ----------

    def _ensure_entry_editable(self, sheet: Timesheet, entry: TimesheetEntry | None = None) -> None:
        if sheet.status == TimesheetStatus.APPROVED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This timesheet is already fully approved and locked.",
            )
        if entry is not None and entry.approval_slice_id:
            sl = next((s for s in sheet.slices if s.id == entry.approval_slice_id), None)
            if sl is not None and sl.status in (SliceStatus.APPROVED.value, SliceStatus.PENDING.value):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Entries in a pending or approved approval slice are locked.",
                )

    def _enforce_entry_rules(
        self,
        db: Session,
        actor: UserSummaryDTO,
        sheet: Timesheet,
        *,
        entry_date: date,
        hours: float,
        project_id: str | None,
        exclude_entry_id: str | None = None,
        previous_date: date | None = None,
        previous_hours: float | None = None,
    ) -> Decimal:
        if entry_date < sheet.week_start_date or entry_date > sheet.week_end_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Date {entry_date.isoformat()} is outside this timesheet's week "
                    f"({sheet.week_start_date.isoformat()} to {sheet.week_end_date.isoformat()})."
                ),
            )
        if entry_date > _today_local():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Future days cannot be logged yet.",
            )

        dec_hours = _to_decimal_hours(hours)
        if dec_hours is None or not _is_quarter_step(dec_hours):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Hours must be greater than 0 and in 0.25h steps (e.g. 0.25, 0.5, 0.75, 1.0).",
            )

        day_cap = day_cap_hours(actor.weekly_capacity_hours, entry_date)
        week_cap = weekly_cap_hours(actor.weekly_capacity_hours)

        # Cutting hours on the same day is always allowed so users can fix an over-cap sheet
        is_cutting_same_day = (
            previous_date is not None
            and previous_date == entry_date
            and previous_hours is not None
            and dec_hours < (_to_decimal_hours(previous_hours) or Decimal(0))
        )
        if not is_cutting_same_day:
            existing_day_total = Decimal(0)
            existing_week_total = Decimal(0)
            for e in sheet.entries:
                if e.id == exclude_entry_id:
                    continue
                d = _to_decimal_hours(e.hours)
                if d is not None and d > 0:
                    existing_week_total += d
                    if e.entry_date == entry_date:
                        existing_day_total += d

            new_day_total = existing_day_total + dec_hours
            if new_day_total > day_cap:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"{entry_date.isoformat()} would total {float(new_day_total):g}h, "
                        f"exceeding the daily cap of {float(day_cap):g}h."
                    ),
                )

            new_week_total = existing_week_total + dec_hours
            if new_week_total > week_cap:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Weekly total would reach {float(new_week_total):g}h, "
                        f"exceeding your contracted weekly capacity of {float(week_cap):g}h."
                    ),
                )

        if project_id:
            user_project_ids = {p.id for p in projects_contract.list_user_projects(db, actor.id)}
            if project_id not in user_project_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="You are not assigned to the selected project.",
                )

        return dec_hours

    def add_entry(
        self,
        db: Session,
        actor_user_id: str,
        timesheet_id: str,
        payload: TimesheetEntryCreate,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        sheet = timesheet_repo.get_timesheet_by_id(db, timesheet_id)
        if sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        self._ensure_entry_editable(sheet)

        if sheet.week_start_date != _monday_of(_today_local()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Manual entries can only be added to the current week's timesheet.",
            )

        dec_hours = self._enforce_entry_rules(
            db,
            actor,
            sheet,
            entry_date=payload.entry_date,
            hours=payload.hours,
            project_id=payload.project_id or None,
        )

        # If adding to a project whose slice is already approved/pending, block
        if payload.project_id:
            existing_slice = next(
                (
                    s
                    for s in sheet.slices
                    if s.project_id == payload.project_id
                    and s.status in (SliceStatus.APPROVED.value, SliceStatus.PENDING.value)
                ),
                None,
            )
            if existing_slice is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Entries for {existing_slice.project_code} are already submitted or approved.",
                )
        else:
            existing_internal = next(
                (
                    s
                    for s in sheet.slices
                    if s.project_id is None
                    and s.status in (SliceStatus.APPROVED.value, SliceStatus.PENDING.value)
                ),
                None,
            )
            if existing_internal is not None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Internal entries for this week are already submitted or approved.",
                )

        entry = TimesheetEntry(
            timesheet_id=sheet.id,
            entry_date=payload.entry_date,
            project_id=payload.project_id or None,
            task_key=payload.task_key.strip().upper(),
            title=payload.title.strip(),
            notes=payload.notes.strip(),
            hours=float(dec_hours),
            source=EntrySource.MANUAL.value,
            is_suggested=False,
            user_edited=True,
        )
        db.add(entry)
        db.commit()
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        return self._serialize_timesheet(db, reloaded)

    def update_entry(
        self,
        db: Session,
        actor_user_id: str,
        timesheet_id: str,
        entry_id: str,
        payload: TimesheetEntryUpdate,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        sheet = timesheet_repo.get_timesheet_by_id(db, timesheet_id)
        if sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        entry = timesheet_repo.get_entry_by_id(db, entry_id, sheet.id)
        if entry is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet entry not found.")
        self._ensure_entry_editable(sheet, entry)

        new_date = payload.entry_date if payload.entry_date is not None else entry.entry_date
        new_hours = payload.hours if payload.hours is not None else entry.hours
        if payload.clear_project:
            new_project_id = None
        elif payload.project_id is not None:
            new_project_id = payload.project_id or None
        else:
            new_project_id = entry.project_id

        dec_hours = self._enforce_entry_rules(
            db,
            actor,
            sheet,
            entry_date=new_date,
            hours=new_hours,
            project_id=new_project_id,
            exclude_entry_id=entry.id,
            previous_date=entry.entry_date,
            previous_hours=entry.hours,
        )

        if payload.entry_date is not None:
            entry.entry_date = payload.entry_date
        if payload.clear_project:
            entry.project_id = None
        elif payload.project_id is not None:
            entry.project_id = payload.project_id or None
        if payload.task_key is not None:
            entry.task_key = payload.task_key.strip().upper()
        if payload.title is not None:
            entry.title = payload.title.strip()
        if payload.notes is not None:
            entry.notes = payload.notes.strip()
        if payload.hours is not None:
            entry.hours = float(dec_hours)
        entry.user_edited = True

        db.commit()
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        return self._serialize_timesheet(db, reloaded)

    def delete_entry(
        self,
        db: Session,
        actor_user_id: str,
        timesheet_id: str,
        entry_id: str,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        sheet = timesheet_repo.get_timesheet_by_id(db, timesheet_id)
        if sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        entry = timesheet_repo.get_entry_by_id(db, entry_id, sheet.id)
        if entry is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet entry not found.")
        self._ensure_entry_editable(sheet, entry)

        db.delete(entry)
        db.commit()
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        return self._serialize_timesheet(db, reloaded)

    # ---------- Validation & Split Approval Submission ----------

    def validate_entries(
        self,
        db: Session,
        sheet: Timesheet,
    ) -> tuple[list[str], dict[str, list[str]]]:
        """
        Implements `TimesheetService.validateEntries()` from the Sequence & Activity diagrams.
        Returns (general_errors, entry_errors_by_id).
        """
        general_errors: list[str] = []
        entry_errors: dict[str, list[str]] = defaultdict(list)

        if not sheet.entries:
            general_errors.append("Add at least one timesheet entry before submitting.")
            return general_errors, dict(entry_errors)

        owner = identity_contract.get_user_summary(db, sheet.user_id)
        weekly_cap = owner.weekly_capacity_hours if owner else 40.0
        today = _today_local()

        active_projects = {p.id: p for p in projects_contract.list_active_projects(db)}
        user_project_ids = {p.id for p in projects_contract.list_user_projects(db, sheet.user_id)}
        hours_by_day: dict[date, list[TimesheetEntry]] = defaultdict(list)

        for entry in sheet.entries:
            if entry.entry_date < sheet.week_start_date or entry.entry_date > sheet.week_end_date:
                entry_errors[entry.id].append(
                    f"Date {entry.entry_date.isoformat()} is outside {sheet.week_start_date.isoformat()} to {sheet.week_end_date.isoformat()}."
                )
            elif entry.entry_date > today:
                entry_errors[entry.id].append("Future days cannot be logged yet.")

            if len((entry.title or "").strip()) < 2:
                entry_errors[entry.id].append("Task description must be at least 2 characters.")

            dec_hours = _to_decimal_hours(entry.hours)
            if dec_hours is None or dec_hours <= 0:
                entry_errors[entry.id].append("Hours must be greater than 0.")
            elif not _is_quarter_step(dec_hours):
                entry_errors[entry.id].append("Hours must be in 0.25h steps (e.g. 0.25, 0.5, 0.75, 1.0).")
            elif dec_hours > Decimal(24):
                entry_errors[entry.id].append("A single entry cannot exceed 24 hours.")

            if entry.project_id:
                if entry.project_id not in active_projects:
                    entry_errors[entry.id].append("Referenced project is inactive or no longer exists.")
                elif entry.project_id not in user_project_ids:
                    entry_errors[entry.id].append("You are not assigned to the referenced project.")

            hours_by_day[entry.entry_date].append(entry)

        week_cap = weekly_cap_hours(weekly_cap)
        week_total = Decimal(0)
        for day, day_entries in sorted(hours_by_day.items()):
            day_cap = day_cap_hours(weekly_cap, day)
            day_total = sum(
                (_to_decimal_hours(e.hours) or Decimal(0))
                for e in day_entries
                if (_to_decimal_hours(e.hours) or Decimal(0)) > 0
            )
            week_total += day_total
            if day_total > day_cap:
                general_errors.append(
                    f"Total logged hours on {day.isoformat()} ({float(day_total):g}h) exceed the daily cap ({float(day_cap):g}h)."
                )
                for e in day_entries:
                    entry_errors[e.id].append(
                        f"Daily total on {day.isoformat()} ({float(day_total):g}h) exceeds {float(day_cap):g}h cap."
                    )

        if week_total > week_cap:
            general_errors.append(
                f"Total weekly hours ({float(week_total):g}h) exceed your contracted weekly capacity ({float(week_cap):g}h)."
            )

        return general_errors, dict(entry_errors)

    def _resolve_sector_or_dept_manager_id(
        self, db: Session, employee: UserSummaryDTO
    ) -> tuple[str | None, str]:
        if employee.manager_id:
            mgr = identity_contract.get_user_summary(db, employee.manager_id)
            if mgr and mgr.is_active:
                return mgr.id, "manager"
        dept_mgr = identity_contract.get_department_manager(db, employee.department_code)
        if dept_mgr and dept_mgr.id != employee.id:
            return dept_mgr.id, "manager"
        return None, "leadership"

    def _recompute_timesheet_status(self, sheet: Timesheet) -> None:
        if not sheet.slices:
            sheet.status = TimesheetStatus.DRAFT.value
            return
        statuses = {sl.status for sl in sheet.slices}
        if statuses == {SliceStatus.APPROVED.value}:
            sheet.status = TimesheetStatus.APPROVED.value
        elif SliceStatus.REJECTED.value in statuses:
            sheet.status = TimesheetStatus.CHANGES_REQUESTED.value
        elif SliceStatus.APPROVED.value in statuses:
            sheet.status = TimesheetStatus.PARTIALLY_APPROVED.value
        else:
            sheet.status = TimesheetStatus.SUBMITTED.value

    def submit_timesheet(
        self,
        db: Session,
        actor_user_id: str,
        timesheet_id: str,
        ctx: RequestContext,
    ) -> TimesheetOut:
        actor = self._require_actor(db, actor_user_id)
        sheet = timesheet_repo.get_timesheet_by_id(db, timesheet_id)
        if sheet is None or sheet.user_id != actor.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet not found.")
        if sheet.status == TimesheetStatus.APPROVED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This timesheet is already approved.",
            )

        policy = timesheet_repo.get_or_create_policy(
            db, default_friday_only=get_settings().timesheet_friday_only_submission
        )
        if policy.friday_only_submission and _today_local().weekday() != 4:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Weekly timesheets can only be submitted on Fridays.",
            )

        # 1. Validate entries (Sequence diagram loop: invalid -> highlightInvalidEntries)
        general_errors, entry_errors = self.validate_entries(db, sheet)
        if general_errors or entry_errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "message": "Timesheet contains invalid entries. Please fix highlighted rows and resubmit.",
                    "general_errors": general_errors,
                    "entry_errors": entry_errors,
                },
            )

        # 2. Preserve already-approved or pending slices; rebuild slices for editable/rejected entries
        locked_slice_ids = {
            sl.id
            for sl in sheet.slices
            if sl.status in (SliceStatus.APPROVED.value, SliceStatus.PENDING.value)
        }
        # Delete rejected slices so clean fresh pending slices are created for the resubmitted work
        for sl in list(sheet.slices):
            if sl.id not in locked_slice_ids:
                for ent in list(sl.entries):
                    ent.approval_slice_id = None
                db.delete(sl)
        db.flush()

        editable_entries = [
            e for e in sheet.entries if e.approval_slice_id not in locked_slice_ids
        ]
        if not editable_entries:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="All entries on this timesheet have already been submitted or approved.",
            )

        active_projects = {p.id: p for p in projects_contract.list_active_projects(db)}

        # Group editable entries according to Surge's exact split-approval routing rules
        # Key: (scope_type, project_id_or_none, approver_user_id_or_none, approver_role)
        grouped_slices: dict[tuple[str, str | None, str | None, str], list[TimesheetEntry]] = defaultdict(list)

        if actor.role == "manager":
            # Sector / Department Manager approval is ALWAYS sent straight to Leadership
            for e in editable_entries:
                grouped_slices[("leadership_review", None, None, "leadership")].append(e)
        elif actor.role == "leadership":
            # Leadership peer approval
            for e in editable_entries:
                grouped_slices[("leadership_review", None, None, "leadership")].append(e)
        elif actor.role == "project_manager":
            # PM cannot self-approve -> sent straight to their Sector Manager
            mgr_id, mgr_role = self._resolve_sector_or_dept_manager_id(db, actor)
            for e in editable_entries:
                grouped_slices[("manager_review", None, mgr_id, mgr_role)].append(e)
        else:
            # Base Employee:
            # - Project work -> sent ONLY to that project's PM (per project!)
            # - Internal / non-project work -> sent straight to their Sector/Department Manager
            mgr_id, mgr_role = self._resolve_sector_or_dept_manager_id(db, actor)
            for e in editable_entries:
                if e.project_id and e.project_id in active_projects:
                    proj = active_projects[e.project_id]
                    if proj.pm_detected and proj.project_manager_id != actor.id:
                        grouped_slices[("project", proj.id, proj.project_manager_id, "project_manager")].append(e)
                    else:
                        # Project has no detected PM yet -> route to Sector Manager
                        grouped_slices[("project", proj.id, mgr_id, mgr_role)].append(e)
                else:
                    grouped_slices[("internal", None, mgr_id, mgr_role)].append(e)

        now = _utcnow()
        created_slices_summary: list[dict] = []
        for (scope_type, proj_id, approver_id, approver_role), entries in grouped_slices.items():
            proj = active_projects.get(proj_id) if proj_id else None
            total_hrs = round(sum(float(e.hours) for e in entries), 2)
            sl = TimesheetApprovalSlice(
                timesheet_id=sheet.id,
                scope_type=scope_type,
                project_id=proj.id if proj else None,
                project_code=proj.code if proj else "",
                project_name=(
                    proj.name
                    if proj
                    else (
                        "Manager Timesheet"
                        if scope_type == "leadership_review"
                        else ("PM Timesheet" if scope_type == "manager_review" else "Internal / Non-Project")
                    )
                ),
                approver_user_id=approver_id,
                approver_role=approver_role,
                status=SliceStatus.PENDING.value,
                total_hours=total_hrs,
            )
            db.add(sl)
            db.flush()
            for e in entries:
                e.approval_slice_id = sl.id
            created_slices_summary.append(
                {
                    "slice_id": sl.id,
                    "scope_type": scope_type,
                    "project_code": sl.project_code,
                    "approver_role": approver_role,
                    "approver_user_id": approver_id,
                    "hours": total_hrs,
                }
            )

        sheet.submitted_at = now
        db.flush()
        db.expire(sheet, ["slices", "entries"])
        reloaded = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert reloaded is not None
        self._recompute_timesheet_status(reloaded)

        identity_contract.record_audit_log(
            db,
            event_type="timesheet.submitted",
            status="success",
            detail=(
                f"{actor.full_name} submitted week {sheet.week_start_date.isoformat()} timesheet "
                f"across {len(created_slices_summary)} approval slice(s)"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "timesheet_id": sheet.id,
                "week_start": sheet.week_start_date.isoformat(),
                "slices": created_slices_summary,
            },
        )
        db.commit()
        event_bus.publish(
            DomainEvent(
                name="timesheets.submitted",
                payload={"timesheet_id": sheet.id, "user_id": actor.id},
            )
        )
        final_sheet = timesheet_repo.get_timesheet_by_id(db, sheet.id)
        assert final_sheet is not None
        return self._serialize_timesheet(db, final_sheet)

    # ---------- Approvals Queue & Decisions (PMs, Managers & Leadership ONLY) ----------

    def _serialize_approval_slice(
        self,
        db: Session,
        sl: TimesheetApprovalSlice,
        project_map: dict[str, ProjectSummaryDTO],
    ) -> ApprovalSliceDetailOut:
        sheet = sl.timesheet
        employee = identity_contract.get_user_summary(db, sheet.user_id)
        privacy = identity_contract.get_privacy_flags(db, sheet.user_id)
        hide_titles = not privacy.share_activity_titles_with_manager

        approver = (
            identity_contract.get_user_summary(db, sl.approver_user_id)
            if sl.approver_user_id
            else None
        )
        decider = (
            identity_contract.get_user_summary(db, sl.decided_by_user_id)
            if sl.decided_by_user_id
            else None
        )

        slice_map = {sl.id: sl}
        entries_out = [
            self._serialize_entry(e, project_map, slice_map, hide_titles=hide_titles)
            for e in sorted(sl.entries, key=lambda x: (x.entry_date, x.created_at))
        ]

        return ApprovalSliceDetailOut(
            id=sl.id,
            timesheet_id=sheet.id,
            employee_id=sheet.user_id,
            employee_name=employee.full_name if employee else "Employee",
            employee_email=employee.email if employee else "",
            employee_department=employee.department_name if employee else "",
            employee_role=employee.role if employee else "employee",
            weekly_capacity_hours=employee.weekly_capacity_hours if employee else 40.0,
            week_start_date=sheet.week_start_date,
            week_end_date=sheet.week_end_date,
            scope_type=sl.scope_type,
            project_id=sl.project_id,
            project_code=sl.project_code,
            project_name=sl.project_name or "Internal / Non-Project",
            approver_role=sl.approver_role,
            approver_name=(
                approver.full_name
                if approver
                else ("Leadership Team" if sl.approver_role == "leadership" else "Department Manager")
            ),
            status=SliceStatus(sl.status),
            total_hours=round(float(sl.total_hours), 2),
            decision_note=sl.decision_note or "",
            decided_by_name=decider.full_name if decider else None,
            decided_at=_as_utc(sl.decided_at),
            titles_hidden_by_privacy=hide_titles,
            entries=entries_out,
        )

    def list_approval_queue(
        self,
        db: Session,
        actor_user_id: str,
        ctx: RequestContext,
        *,
        status_filter: str | None = None,
    ) -> list[ApprovalSliceDetailOut]:
        actor = self._require_actor(db, actor_user_id)
        if not self._can_approve_role(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Timesheet approvals are restricted to Project Managers, Managers, and Leadership.",
            )

        if actor.is_leadership:
            slices = timesheet_repo.list_slices_for_approver(
                db, approver_role="leadership", status=status_filter
            )
            # Prevent leadership self-approval from cluttering queue
            slices = [s for s in slices if s.timesheet.user_id != actor.id]
        else:
            slices = timesheet_repo.list_slices_for_approver(
                db, approver_user_id=actor.id, status=status_filter
            )

        project_map = {p.id: p for p in projects_contract.list_active_projects(db)}
        return [self._serialize_approval_slice(db, sl, project_map) for sl in slices]

    def decide_approval_slice(
        self,
        db: Session,
        actor_user_id: str,
        slice_id: str,
        payload: ApprovalDecisionRequest,
        ctx: RequestContext,
    ) -> ApprovalSliceDetailOut:
        actor = self._require_actor(db, actor_user_id)
        if not self._can_approve_role(actor):
            self._deny(
                db,
                actor,
                ctx,
                "Timesheet approvals are restricted to Project Managers, Managers, and Leadership.",
                metadata={"slice_id": slice_id},
            )

        sl = timesheet_repo.get_slice_by_id(db, slice_id)
        if sl is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Timesheet approval item not found."
            )

        if sl.timesheet.user_id == actor.id:
            self._deny(
                db,
                actor,
                ctx,
                "You cannot approve or reject your own timesheet.",
                metadata={"slice_id": slice_id},
            )

        # Verify caller is the designated approver for this slice
        authorized = False
        if sl.approver_role == "leadership" and actor.is_leadership:
            authorized = True
        elif sl.approver_user_id == actor.id:
            authorized = True

        if not authorized:
            self._deny(
                db,
                actor,
                ctx,
                "You are not the assigned approver for this timesheet section.",
                metadata={"slice_id": slice_id, "project_code": sl.project_code},
            )

        if sl.status != SliceStatus.PENDING.value:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This timesheet section has already been {sl.status}.",
            )

        note = payload.note.strip()
        if payload.decision == "reject" and len(note) < 3:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please provide a short reason (min 3 characters) when rejecting a timesheet.",
            )

        now = _utcnow()
        sl.status = (
            SliceStatus.APPROVED.value if payload.decision == "approve" else SliceStatus.REJECTED.value
        )
        sl.decision_note = note or ("Approved" if payload.decision == "approve" else "")
        sl.decided_by_user_id = actor.id
        sl.decided_at = now
        db.flush()
        db.expire(sl.timesheet, ["slices", "entries"])

        sheet = timesheet_repo.get_timesheet_by_id(db, sl.timesheet_id)
        assert sheet is not None
        self._recompute_timesheet_status(sheet)

        identity_contract.record_audit_log(
            db,
            event_type=f"timesheet.slice_{sl.status}",
            status="success",
            detail=(
                f"{actor.full_name} {sl.status} {sl.project_name} timesheet slice "
                f"({sl.total_hours}h) for week {sheet.week_start_date.isoformat()}"
            ),
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=sheet.user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={
                "timesheet_id": sheet.id,
                "slice_id": sl.id,
                "project_code": sl.project_code,
                "scope_type": sl.scope_type,
                "decision": payload.decision,
                "note": sl.decision_note,
            },
        )
        db.commit()

        reloaded_sl = timesheet_repo.get_slice_by_id(db, sl.id)
        assert reloaded_sl is not None
        project_map = {p.id: p for p in projects_contract.list_active_projects(db)}
        return self._serialize_approval_slice(db, reloaded_sl, project_map)

    def cleanup_user_timesheets(self, db: Session, user_id: str, actor_user_id: str) -> int:
        return timesheet_repo.cleanup_user_records(db, user_id)


timesheet_service = TimesheetService()
