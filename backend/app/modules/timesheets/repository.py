from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.timesheets.models import Timesheet, TimesheetLine


class TimesheetRepository:
    """Data-access layer strictly scoped to timesheets-owned tables."""

    def get_for_week(self, db: Session, *, user_id: str, week_start: date) -> Timesheet | None:
        return db.scalar(
            select(Timesheet).where(Timesheet.user_id == user_id, Timesheet.week_start == week_start)
        )

    def get(self, db: Session, timesheet_id: str) -> Timesheet | None:
        return db.get(Timesheet, timesheet_id)

    def get_line(self, db: Session, line_id: str) -> TimesheetLine | None:
        return db.get(TimesheetLine, line_id)

    def list_lines(self, db: Session, *, timesheet_id: str) -> list[TimesheetLine]:
        stmt = (
            select(TimesheetLine)
            .where(TimesheetLine.timesheet_id == timesheet_id)
            .order_by(TimesheetLine.day.asc())
        )
        return list(db.scalars(stmt).all())

    def add(self, db: Session, row: Timesheet | TimesheetLine) -> None:
        db.add(row)
        db.flush()

    def delete(self, db: Session, row: TimesheetLine) -> None:
        db.delete(row)


timesheet_repo = TimesheetRepository()
