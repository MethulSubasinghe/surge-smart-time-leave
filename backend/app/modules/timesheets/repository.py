from collections.abc import Collection
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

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


class TimesheetRepository:
    """Data-access layer strictly scoped to timesheets-owned tables."""

    def get_for_week(self, db: Session, *, user_id: str, week_start: date) -> Timesheet | None:
        # Locked: two opens of the same week must not sync suggestions at once (no-op on SQLite).
        return db.scalar(
            select(Timesheet).where(Timesheet.user_id == user_id, Timesheet.week_start == week_start).with_for_update()
        )

    def get(self, db: Session, timesheet_id: str, *, for_update: bool = False) -> Timesheet | None:
        return db.get(Timesheet, timesheet_id, with_for_update=for_update or None, populate_existing=for_update)

    def get_line(self, db: Session, line_id: str) -> TimesheetLine | None:
        return db.get(TimesheetLine, line_id)

    def list_locked(self, db: Session, *, user_id: str, start: date, end: date) -> list[Timesheet]:
        """Submitted or approved sheets of the weeks that start in this period."""
        return list(db.scalars(
            select(Timesheet)
            .where(
                Timesheet.user_id == user_id,
                Timesheet.week_start.between(start, end),
                Timesheet.status.not_in((TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value)),
            )
            .order_by(Timesheet.week_start)
        ).all())

    def lock_weeks(self, db: Session, *, user_id: str, start: date, end: date) -> list[Timesheet]:
        """Every existing sheet of the weeks that start in this period, whatever its status, in week order."""
        stmt = (
            select(Timesheet)
            .where(Timesheet.user_id == user_id, Timesheet.week_start.between(start, end))
            .order_by(Timesheet.week_start)
            .with_for_update()
        )
        return list(db.scalars(stmt.execution_options(populate_existing=True)).all())

    def list_all_locked(self, db: Session) -> list[Timesheet]:
        """Submitted or approved sheets of everyone."""
        return list(db.scalars(select(Timesheet).where(
            Timesheet.status.not_in((TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value)))).all())

    def list_lines(self, db: Session, *, timesheet_id: str) -> list[TimesheetLine]:
        stmt = (
            select(TimesheetLine)
            .where(TimesheetLine.timesheet_id == timesheet_id)
            .order_by(TimesheetLine.day.asc())
        )
        return list(db.scalars(stmt).all())

    def list_answered_elsewhere(self, db: Session, *, user_id: str, timesheet_id: str) -> set[str]:
        """Meetings the person already counted in another week: confirmed or edited there, or submitted with it."""
        rows = db.scalars(
            select(TimesheetLine.evidence_ids)
            .join(Timesheet, Timesheet.id == TimesheetLine.timesheet_id)
            .where(
                Timesheet.user_id == user_id,
                Timesheet.id != timesheet_id,
                TimesheetLine.source == LineSource.CALENDAR.value,
                TimesheetLine.status != LineStatus.REMOVED.value,
                (TimesheetLine.status != LineStatus.SUGGESTED.value)
                | Timesheet.status.not_in((TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value)),
            )
        )
        return {evidence_id for ids in rows for evidence_id in ids or []}

    def list_submitted_lines(
        self, db: Session, *, start: date, end: date, user_ids: Collection[str] | None = None,
        project_id: str | None = None,
    ) -> list[tuple[str, str, TimesheetLine]]:
        """(person, sheet status, line) of submitted and approved sheets, by the day of the line."""
        stmt = (
            select(Timesheet.user_id, Timesheet.status, TimesheetLine)
            .join(TimesheetLine, TimesheetLine.timesheet_id == Timesheet.id)
            .where(
                TimesheetLine.day.between(start, end),
                Timesheet.status.not_in((TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value)),
            )
        )
        if user_ids is not None:
            stmt = stmt.where(Timesheet.user_id.in_(user_ids))
        if project_id is not None:
            stmt = stmt.where(TimesheetLine.project_id == project_id)
        return [tuple(row) for row in db.execute(stmt)]

    def list_submitted_plans(
        self, db: Session, *, project_id: str, start: date, end: date
    ) -> list[tuple[str, date, Decimal, str]]:
        """(person, week, allocation, variance reason) of submitted and approved sheets with a plan."""
        rows = db.execute(
            select(Timesheet.user_id, Timesheet.week_start, VarianceReason.allocated_hours, VarianceReason.reason)
            .join(VarianceReason, VarianceReason.timesheet_id == Timesheet.id)
            .where(
                VarianceReason.project_id == project_id,
                Timesheet.week_start.between(start, end),
                Timesheet.status.not_in((TimesheetStatus.DRAFT.value, TimesheetStatus.RETURNED.value)),
            )
        )
        return [tuple(row) for row in rows]

    def get_approval(self, db: Session, approval_id: str) -> GroupApproval | None:
        return db.get(GroupApproval, approval_id)

    def list_approvals(self, db: Session, *, timesheet_id: str) -> list[GroupApproval]:
        # populate_existing: steps already loaded this session are re-read, e.g. after taking the sheet lock.
        stmt = select(GroupApproval).where(GroupApproval.timesheet_id == timesheet_id)
        return list(db.scalars(stmt.execution_options(populate_existing=True)).all())

    def list_pending_for_approver(self, db: Session, *, approver_user_id: str) -> list[GroupApproval]:
        stmt = select(GroupApproval).where(
            GroupApproval.approver_user_id == approver_user_id,
            GroupApproval.decision == ApprovalDecision.PENDING.value,
        )
        return list(db.scalars(stmt).all())

    def list_approved_finals(self, db: Session, *, approver_user_id: str | None, limit: int = 50) -> list[GroupApproval]:
        """Final steps of currently approved sheets, most recent week first; None means every approver."""
        stmt = (
            select(GroupApproval)
            .join(Timesheet, Timesheet.id == GroupApproval.timesheet_id)
            .where(
                GroupApproval.project_id.is_(None),
                GroupApproval.decision == ApprovalDecision.APPROVED.value,
                Timesheet.status == TimesheetStatus.APPROVED.value,
            )
            .order_by(Timesheet.week_start.desc(), GroupApproval.decided_at.desc())
            .limit(limit)
        )
        if approver_user_id is not None:
            stmt = stmt.where(GroupApproval.approver_user_id == approver_user_id)
        return list(db.scalars(stmt).all())

    def list_variance_reasons(self, db: Session, *, timesheet_id: str) -> list[VarianceReason]:
        return list(db.scalars(select(VarianceReason).where(VarianceReason.timesheet_id == timesheet_id)).all())

    def delete_variance_reasons(self, db: Session, *, timesheet_id: str) -> None:
        db.execute(delete(VarianceReason).where(VarianceReason.timesheet_id == timesheet_id))

    def list_leave_entries(self, db: Session, *, timesheet_id: str) -> list[LeaveEntry]:
        return list(db.scalars(
            select(LeaveEntry)
            .where(LeaveEntry.timesheet_id == timesheet_id)
            .order_by(LeaveEntry.day, LeaveEntry.start_time)
        ).all())

    def list_leave_entry_days(self, db: Session) -> list[tuple[str, date, str | None]]:
        """(timesheet, day, leave request) of every saved entry; the request is None for a holiday."""
        return [tuple(row) for row in db.execute(
            select(LeaveEntry.timesheet_id, LeaveEntry.day, LeaveEntry.leave_request_id))]

    def delete_leave_entries(self, db: Session, *, timesheet_id: str) -> None:
        db.execute(delete(LeaveEntry).where(LeaveEntry.timesheet_id == timesheet_id))

    def get_variance_setting(self, db: Session, *, for_update: bool = False) -> VarianceSetting | None:
        return db.get(VarianceSetting, 1, with_for_update=for_update or None, populate_existing=for_update)

    def add(
        self, db: Session,
        row: Timesheet | TimesheetLine | GroupApproval | VarianceReason | VarianceSetting | LeaveEntry,
    ) -> None:
        db.add(row)
        db.flush()

    def delete(self, db: Session, row: TimesheetLine) -> None:
        db.delete(row)


timesheet_repo = TimesheetRepository()
