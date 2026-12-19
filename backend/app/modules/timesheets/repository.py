from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.modules.timesheets.models import (
    Timesheet,
    TimesheetApprovalSlice,
    TimesheetEntry,
    TimesheetPolicy,
)


class TimesheetRepository:
    """Data-access layer strictly scoped to timesheets-owned tables."""

    def get_timesheet_by_id(self, db: Session, timesheet_id: str) -> Timesheet | None:
        stmt = (
            select(Timesheet)
            .options(
                joinedload(Timesheet.entries),
                joinedload(Timesheet.slices).joinedload(TimesheetApprovalSlice.entries),
            )
            .where(Timesheet.id == timesheet_id)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def get_timesheet_for_user_week(
        self, db: Session, user_id: str, week_start_date: date
    ) -> Timesheet | None:
        stmt = (
            select(Timesheet)
            .options(
                joinedload(Timesheet.entries),
                joinedload(Timesheet.slices).joinedload(TimesheetApprovalSlice.entries),
            )
            .where(
                Timesheet.user_id == user_id,
                Timesheet.week_start_date == week_start_date,
            )
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def get_entry_by_id(
        self, db: Session, entry_id: str, timesheet_id: str
    ) -> TimesheetEntry | None:
        return db.scalar(
            select(TimesheetEntry).where(
                TimesheetEntry.id == entry_id,
                TimesheetEntry.timesheet_id == timesheet_id,
            )
        )

    def get_slice_by_id(self, db: Session, slice_id: str) -> TimesheetApprovalSlice | None:
        stmt = (
            select(TimesheetApprovalSlice)
            .options(
                joinedload(TimesheetApprovalSlice.timesheet),
                joinedload(TimesheetApprovalSlice.entries),
            )
            .where(TimesheetApprovalSlice.id == slice_id)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def list_slices_for_approver(
        self,
        db: Session,
        *,
        approver_user_id: str | None = None,
        approver_role: str | None = None,
        status: str | None = None,
    ) -> list[TimesheetApprovalSlice]:
        stmt = (
            select(TimesheetApprovalSlice)
            .options(
                joinedload(TimesheetApprovalSlice.timesheet),
                joinedload(TimesheetApprovalSlice.entries),
            )
            .order_by(TimesheetApprovalSlice.created_at.desc())
        )
        if approver_user_id is not None:
            stmt = stmt.where(TimesheetApprovalSlice.approver_user_id == approver_user_id)
        if approver_role is not None:
            stmt = stmt.where(TimesheetApprovalSlice.approver_role == approver_role)
        if status:
            stmt = stmt.where(TimesheetApprovalSlice.status == status)
        return list(db.execute(stmt).unique().scalars().all())

    def get_or_create_policy(
        self, db: Session, *, default_friday_only: bool = True
    ) -> TimesheetPolicy:
        row = db.get(TimesheetPolicy, "default")
        if row is None:
            row = TimesheetPolicy(
                id="default",
                friday_only_submission=default_friday_only,
            )
            db.add(row)
            db.flush()
        return row

    def cleanup_user_records(self, db: Session, user_id: str) -> int:
        """Removes timesheets owned by a terminated user and detaches reviewer FKs."""
        removed = 0
        own_sheets = list(
            db.scalars(select(Timesheet).where(Timesheet.user_id == user_id)).all()
        )
        for sheet in own_sheets:
            db.delete(sheet)
            removed += 1

        as_approver = list(
            db.scalars(
                select(TimesheetApprovalSlice).where(
                    TimesheetApprovalSlice.approver_user_id == user_id
                )
            ).all()
        )
        for sl in as_approver:
            sl.approver_user_id = None

        as_decider = list(
            db.scalars(
                select(TimesheetApprovalSlice).where(
                    TimesheetApprovalSlice.decided_by_user_id == user_id
                )
            ).all()
        )
        for sl in as_decider:
            sl.decided_by_user_id = None

        db.flush()
        return removed


timesheet_repo = TimesheetRepository()
