"""
Public contract facade for modules/leave.

Other modules (timesheets, reports) MUST import only from this module. leave itself never
imports timesheets.
"""

from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.working_time import WORK_END, WORK_START, day_limit
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.leave.calculation import LeaveDay, calculate_leave, week_start
from app.modules.leave.models import LeavePart
from app.modules.leave.repository import leave_repo
from app.modules.leave.service import APPROVED, LeaveBalance, LeavePeriod, WeekGuard, leave_service

__all__ = [
    "LeaveBalance", "LeaveContract", "LeaveDay", "LeavePart", "LeavePeriod", "TimeOff", "calculate_leave",
    "leave_contract", "week_start",
]


@dataclass(frozen=True)
class TimeOff:
    """Working hours of one day that are not for work. Never says which type of leave, or why."""

    day: date
    kind: str  # leave | holiday
    hours: Decimal
    start: time  # blocked period in business time
    end: time
    leave_request_id: str | None = None  # None for a holiday


class LeaveContract:
    def list_holidays(self, db: Session, *, start: date, end: date) -> dict[date, str]:
        """Holiday names by date, start and end included."""
        return {h.day: h.name for h in leave_repo.list_holidays(db, start=start, end=end)}

    def get_balances(self, db: Session, *, user_id: str, year: int) -> list[LeaveBalance]:
        """The caller must check who may see them. Empty for an unknown person."""
        person = identity_contract.get_user_summary(db, user_id)
        return leave_service.calculate_balances(db, person, year) if person else []

    def lock_time_off(self, db: Session, *, user_id: str) -> None:
        """
        Until commit nobody can approve or withdraw this person's leave. A caller that also locks a row
        of its own locks that first: own row, then this, then (inside leave) the request.
        """
        leave_repo.lock_account(db, user_id)

    def time_off(
        self, db: Session, *, user_id: str, weekly_capacity_hours: float, start: date, end: date
    ) -> list[TimeOff]:
        """
        Holidays and approved leave by day, start and end included. Two parts of a day are two entries; a
        holiday replaces leave on the same day; days without working hours have none. Hours are for the weekly
        hours given, so after a change they can differ from the ones the request took from the balance.
        """
        holidays = self.list_holidays(db, start=start, end=end)
        result = [
            TimeOff(day, "holiday", limit, WORK_START, WORK_END)
            for day in holidays if (limit := day_limit(weekly_capacity_hours, day))
        ]
        for row, _ in leave_repo.list_leave_days(db, user_id=user_id, start=start, end=end, statuses=APPROVED):
            hours = calculate_leave(
                weekly_capacity_hours, row.day, row.day, holidays, LeavePart.CUSTOM, row.start_time, row.end_time
            )[0].hours
            if hours:
                result.append(TimeOff(row.day, "leave", hours, row.start_time, row.end_time, row.request_id))
        return sorted(result, key=lambda o: (o.day, o.start))

    def register_week_guard(self, guard: WeekGuard) -> None:
        """
        guard(db, user_id, days) says whether one of these days is in a submitted or approved week (D5). leave
        calls it holding the person's account lock, so it must only read: locking a sheet here can deadlock.
        """
        leave_service.week_guard = guard

    def list_approved(self, db: Session) -> list[LeavePeriod]:
        """All approved leave, also while a cancellation waits for the approver."""
        return leave_service.list_periods(db, statuses=APPROVED)

    def get_period(self, db: Session, request_id: str) -> LeavePeriod | None:
        """Whatever its status. Only a first look: decide on what lock_approved returns."""
        return next(iter(leave_service.list_periods(db, request_id=request_id)), None)

    def lock_approved(self, db: Session, request_id: str) -> LeavePeriod:
        """Locks the account, then the request, as lock_time_off says; 409 unless the leave is approved."""
        return leave_service.lock_approved(db, request_id)

    def correct(
        self, db: Session, actor: UserSummaryDTO, request_id: str, ctx: RequestContext, *,
        remove_days: set[date] | None, reason: str,
    ) -> LeavePeriod:
        """
        An HR correction: cancels the leave (remove_days None) or takes days out of it, and audits it. After
        lock_approved only, and the caller checks the actor and commits. Returns the days that are left.
        """
        return leave_service.correct(db, actor, request_id, ctx, remove_days=remove_days, reason=reason)


leave_contract = LeaveContract()
