from collections.abc import Collection
from datetime import date, time
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.leave.models import (
    LeaveAccount,
    LeaveAdjustment,
    LeaveCancellation,
    LeaveHoliday,
    LeavePaidException,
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

    def paid_hours_submitted_before(
        self, db: Session, request: LeaveRequest, *, year: int, statuses: Collection[str]
    ) -> Decimal:
        """Paid hours in the year of the person's requests of the same type that are older than this one."""
        return db.scalar(
            select(func.sum(LeaveRequestDay.paid_hours))
            .join(LeaveRequest, LeaveRequest.id == LeaveRequestDay.request_id)
            .where(
                LeaveRequest.user_id == request.user_id,
                LeaveRequest.type_id == request.type_id,
                LeaveRequest.status.in_(statuses),
                or_(
                    LeaveRequest.created_at < request.created_at,
                    and_(LeaveRequest.created_at == request.created_at, LeaveRequest.id < request.id),
                ),
                LeaveRequestDay.day.between(date(year, 1, 1), date(year, 12, 31)),
            )
        ) or Decimal(0)

    # ---------- Requests ----------

    def get_request(self, db: Session, request_id: str, *, for_update: bool = False) -> LeaveRequest | None:
        return db.get(LeaveRequest, request_id, with_for_update=for_update or None, populate_existing=for_update)

    def get_request_by_client_id(self, db: Session, *, user_id: str, client_request_id: str) -> LeaveRequest | None:
        return db.scalar(
            select(LeaveRequest).where(
                LeaveRequest.user_id == user_id, LeaveRequest.client_request_id == client_request_id
            )
        )

    def list_requests(
        self, db: Session, *, user_id: str | None = None, approver_id: str | None = None, status: str | None = None
    ) -> list[LeaveRequest]:
        stmt = select(LeaveRequest).order_by(LeaveRequest.created_at.desc())
        if user_id:
            stmt = stmt.where(LeaveRequest.user_id == user_id)
        if approver_id:
            stmt = stmt.where(LeaveRequest.approver_id == approver_id)
        if status:
            stmt = stmt.where(LeaveRequest.status == status)
        return list(db.scalars(stmt).all())

    def list_days(self, db: Session, *, request_id: str) -> list[LeaveRequestDay]:
        stmt = select(LeaveRequestDay).where(LeaveRequestDay.request_id == request_id).order_by(LeaveRequestDay.day)
        return list(db.scalars(stmt).all())

    def get_exception(self, db: Session, *, request_id: str) -> LeavePaidException | None:
        return db.scalar(select(LeavePaidException).where(LeavePaidException.request_id == request_id))

    def latest_cancellation(self, db: Session, *, request_id: str) -> LeaveCancellation | None:
        return db.scalar(
            select(LeaveCancellation)
            .where(LeaveCancellation.request_id == request_id)
            .order_by(LeaveCancellation.created_at.desc())
            .limit(1)
        )

    def list_periods(
        self, db: Session, *, statuses: Collection[str] | None = None, request_id: str | None = None
    ) -> list[tuple[str, str, date, time | None]]:
        """
        (request, person, day, start time) of whole requests, in day order. Columns, not entities: a caller
        may read this before taking the lock without keeping old values in its session.
        """
        stmt = (
            select(LeaveRequest.id, LeaveRequest.user_id, LeaveRequestDay.day, LeaveRequestDay.start_time)
            .join(LeaveRequestDay, LeaveRequestDay.request_id == LeaveRequest.id)
            .order_by(LeaveRequestDay.day)
        )
        if statuses is not None:
            stmt = stmt.where(LeaveRequest.status.in_(statuses))
        if request_id is not None:
            stmt = stmt.where(LeaveRequest.id == request_id)
        return [tuple(row) for row in db.execute(stmt)]

    def list_leave_days(
        self, db: Session, *, user_id: str, start: date, end: date, statuses: Collection[str],
        exclude_request_id: str | None = None,
    ) -> list[tuple[LeaveRequestDay, str]]:
        """The person's days that count hours, each with the status of its request."""
        stmt = (
            select(LeaveRequestDay, LeaveRequest.status)
            .join(LeaveRequest, LeaveRequest.id == LeaveRequestDay.request_id)
            .where(
                LeaveRequest.user_id == user_id,
                LeaveRequest.status.in_(statuses),
                LeaveRequestDay.day.between(start, end),
                LeaveRequestDay.start_time.is_not(None),
            )
        )
        if exclude_request_id:
            stmt = stmt.where(LeaveRequest.id != exclude_request_id)
        return [(day, status) for day, status in db.execute(stmt)]

    def list_people_leave_days(
        self, db: Session, *, user_ids: Collection[str], start: date, end: date, statuses: Collection[str]
    ) -> list[tuple[LeaveRequestDay, str, str, str, bool | None]]:
        """Days that count hours, each with (person, request status, type name, whether a paid exception was approved)."""
        rows = db.execute(
            select(
                LeaveRequestDay, LeaveRequest.user_id, LeaveRequest.status, LeaveType.name, LeavePaidException.approved
            )
            .join(LeaveRequest, LeaveRequest.id == LeaveRequestDay.request_id)
            .join(LeaveType, LeaveType.id == LeaveRequest.type_id)
            .outerjoin(LeavePaidException, LeavePaidException.request_id == LeaveRequest.id)
            .where(
                LeaveRequest.user_id.in_(user_ids),
                LeaveRequest.status.in_(statuses),
                LeaveRequestDay.day.between(start, end),
                LeaveRequestDay.start_time.is_not(None),
            )
        )
        return [tuple(row) for row in rows]

    def count_people_on_leave(
        self, db: Session, *, user_ids: Collection[str], days: Collection[date], statuses: Collection[str]
    ) -> int:
        return db.scalar(
            select(func.count(LeaveRequest.user_id.distinct()))
            .join(LeaveRequestDay, LeaveRequestDay.request_id == LeaveRequest.id)
            .where(
                LeaveRequest.user_id.in_(user_ids),
                LeaveRequest.status.in_(statuses),
                LeaveRequestDay.day.in_(days),
                LeaveRequestDay.start_time.is_not(None),
            )
        )


leave_repo = LeaveRepository()
