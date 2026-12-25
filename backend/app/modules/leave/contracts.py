"""
Public contract facade for modules/leave.

Other modules (timesheets, reports) MUST import only from this module. leave itself never
imports timesheets.
"""

from collections.abc import Collection, Mapping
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
from app.modules.leave.service import APPROVED, PENDING, LeaveBalance, LeavePeriod, WeekGuard, leave_service

__all__ = [
    "ApprovedLeaveDTO", "LeaveBalance", "LeaveContract", "LeaveDay", "LeavePart", "LeavePeriod", "TimeOff",
    "calculate_leave", "leave_contract", "week_start",
]


@dataclass(frozen=True)
class TimeOff:
    """Working hours of one day that are not for work. Never says which type of leave, or why."""

    day: date
    kind: str  # leave | holiday, or pending when asked for
    hours: Decimal
    start: time  # blocked period in business time
    end: time
    leave_request_id: str | None = None  # None for a holiday


@dataclass(frozen=True)
class ApprovedLeaveDTO:
    """One approved leave day as charged when it was decided. The three hours add up to the leave of the day."""

    user_id: str
    day: date
    category: str
    paid_hours: Decimal  # from the balance
    unpaid_hours: Decimal
    paid_exception_hours: Decimal  # above the balance, kept paid after sign-off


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
        people = self.time_off_by_person(db, weekly_hours={user_id: weekly_capacity_hours}, start=start, end=end)
        return people[user_id]

    def time_off_by_person(
        self, db: Session, *, weekly_hours: Mapping[str, float], start: date, end: date, include_pending: bool = False
    ) -> dict[str, list[TimeOff]]:
        """time_off for many people at once; include_pending adds leave that waits for a decision, as kind "pending"."""
        holidays = self.list_holidays(db, start=start, end=end)
        result = {
            user_id: [TimeOff(day, "holiday", limit, WORK_START, WORK_END)
                      for day in holidays if (limit := day_limit(weekly, day))]
            for user_id, weekly in weekly_hours.items()
        }
        for row, user_id, status, _, _ in leave_repo.list_people_leave_days(
                db, user_ids=weekly_hours, start=start, end=end, statuses=APPROVED + PENDING * include_pending):
            hours = calculate_leave(
                weekly_hours[user_id], row.day, row.day, holidays, LeavePart.CUSTOM, row.start_time, row.end_time
            )[0].hours
            if hours:
                kind = "leave" if status in APPROVED else "pending"
                result[user_id].append(TimeOff(row.day, kind, hours, row.start_time, row.end_time, row.request_id))
        return {user_id: sorted(off, key=lambda o: (o.day, o.start)) for user_id, off in result.items()}

    def list_approved_hours(
        self, db: Session, *, user_ids: Collection[str], start: date, end: date
    ) -> list[ApprovedLeaveDTO]:
        """For the HR export only: it names the leave type. The caller must check who may see it."""
        return [
            ApprovedLeaveDTO(
                user_id=user_id, day=row.day, category=type_name, paid_hours=row.paid_hours,
                unpaid_hours=Decimal(0) if kept_paid else row.unpaid_hours,
                paid_exception_hours=row.unpaid_hours if kept_paid else Decimal(0))
            for row, user_id, _, type_name, kept_paid in leave_repo.list_people_leave_days(
                db, user_ids=user_ids, start=start, end=end, statuses=APPROVED)
        ]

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
