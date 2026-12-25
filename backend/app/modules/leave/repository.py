from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.leave.models import (
    LeaveAccount,
    LeaveAdjustment,
    LeaveHoliday,
    LeavePolicy,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
)


class LeaveRepository:
    """Data-access layer strictly scoped to leave-owned tables."""

    # ---------- Types and policies ----------

    def list_types(self, db: Session) -> list[LeaveType]:
        return list(db.scalars(select(LeaveType).order_by(LeaveType.name)).all())

    def get_type(self, db: Session, type_id: str) -> LeaveType | None:
        return db.get(LeaveType, type_id)

    def get_type_by_code(self, db: Session, code: str) -> LeaveType | None:
        return db.scalar(select(LeaveType).where(LeaveType.code == code))

    def list_policies(self, db: Session, *, type_id: str | None = None) -> list[LeavePolicy]:
        stmt = select(LeavePolicy).order_by(LeavePolicy.effective_from)
        if type_id:
            stmt = stmt.where(LeavePolicy.type_id == type_id)
        return list(db.scalars(stmt).all())

    # ---------- Holidays ----------

    def list_holidays(self, db: Session, *, start: date, end: date) -> list[LeaveHoliday]:
        return list(
            db.scalars(
                select(LeaveHoliday).where(LeaveHoliday.day.between(start, end)).order_by(LeaveHoliday.day)
            ).all()
        )

    def get_holiday(self, db: Session, holiday_id: str) -> LeaveHoliday | None:
        return db.get(LeaveHoliday, holiday_id)

    def get_holiday_on(self, db: Session, day: date) -> LeaveHoliday | None:
        return db.scalar(select(LeaveHoliday).where(LeaveHoliday.day == day))

    # ---------- Balances ----------

    def lock_account(self, db: Session, user_id: str) -> LeaveAccount:
        """The person's lock row, created on first use (the lock is a no-op on SQLite)."""
        stmt = select(LeaveAccount).where(LeaveAccount.user_id == user_id).with_for_update()
        account = db.scalar(stmt)
        if account is None:
            try:
                with db.begin_nested():
                    db.add(LeaveAccount(user_id=user_id))
            except IntegrityError:  # a concurrent first use created it
                pass
            account = db.scalars(stmt).one()
        return account

    def list_adjustments(
        self, db: Session, *, user_id: str | None = None, year: int | None = None
    ) -> list[LeaveAdjustment]:
        stmt = select(LeaveAdjustment).order_by(LeaveAdjustment.created_at.desc())
        if user_id:
            stmt = stmt.where(LeaveAdjustment.user_id == user_id)
        if year is not None:
            stmt = stmt.where(LeaveAdjustment.year == year)
        return list(db.scalars(stmt).all())

    def paid_hours_by_type_and_status(
        self, db: Session, *, user_id: str, year: int
    ) -> dict[tuple[str, str], Decimal]:
        """Paid hours on days in the year, so a request across the year end is split between years."""
        rows = db.execute(
            select(LeaveRequest.type_id, LeaveRequest.status, func.sum(LeaveRequestDay.paid_hours))
            .join(LeaveRequestDay, LeaveRequestDay.request_id == LeaveRequest.id)
            .where(
                LeaveRequest.user_id == user_id,
                LeaveRequestDay.day.between(date(year, 1, 1), date(year, 12, 31)),
            )
            .group_by(LeaveRequest.type_id, LeaveRequest.status)
        )
        return {(type_id, status): hours for type_id, status, hours in rows}


leave_repo = LeaveRepository()
