from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.timesheets.models import ApprovalDecision, GroupApproval, Timesheet, TimesheetLine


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

    def list_lines(self, db: Session, *, timesheet_id: str) -> list[TimesheetLine]:
        stmt = (
            select(TimesheetLine)
            .where(TimesheetLine.timesheet_id == timesheet_id)
            .order_by(TimesheetLine.day.asc())
        )
        return list(db.scalars(stmt).all())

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

    def add(self, db: Session, row: Timesheet | TimesheetLine | GroupApproval) -> None:
        db.add(row)
        db.flush()

    def delete(self, db: Session, row: TimesheetLine) -> None:
        db.delete(row)


timesheet_repo = TimesheetRepository()
