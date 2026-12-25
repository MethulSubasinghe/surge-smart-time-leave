"""Pure leave arithmetic (US03, US04): no database and no clock."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.core.working_time import LUNCH_END, LUNCH_START, WORK_END, WORK_START, day_limit
from app.modules.leave.models import LeavePart

_HALF_DAY = time(13)
FULL_TIME_WEEK = Decimal(40)  # policies and per-request limits are stated for a 40h week


@dataclass(frozen=True)
class LeaveDay:
    day: date
    hours: Decimal
    # Blocked period in business time; None when the day counts no hours.
    start: time | None = None
    end: time | None = None


def _quarters(hours: Decimal) -> Decimal:
    return (hours * 4).quantize(Decimal(1), rounding=ROUND_HALF_UP) / 4


def _hours_between(start: time, end: time) -> Decimal:
    seconds = lambda t: t.hour * 3600 + t.minute * 60 + t.second
    return Decimal(max(seconds(end) - seconds(start), 0)) / 3600


def calculate_leave(
    weekly_capacity_hours: float | Decimal,
    start: date,
    end: date,
    holidays: Collection[date],
    part: LeavePart = LeavePart.FULL,
    start_time: time | None = None,
    end_time: time | None = None,
) -> list[LeaveDay]:
    """
    One entry per calendar day from start to end; weekends and holidays count 0 hours.
    Raises ValueError (message fit for the user) on an impossible period.
    """
    if end < start:
        raise ValueError("The end date cannot be before the start date.")
    if part != LeavePart.FULL and start != end:
        raise ValueError("Part of a day can only be chosen for a single day.")
    if part == LeavePart.CUSTOM and (start_time is None or end_time is None or end_time <= start_time):
        raise ValueError("A custom period needs a start time and a later end time.")

    if part == LeavePart.CUSTOM:
        # The same period typed as times must cost the same as the named part.
        named = {
            (WORK_START, WORK_END): LeavePart.FULL,
            (WORK_START, _HALF_DAY): LeavePart.MORNING,
            (_HALF_DAY, WORK_END): LeavePart.AFTERNOON,
        }
        part = named.get((max(start_time, WORK_START), min(end_time, WORK_END)), part)

    result = []
    for n in range((end - start).days + 1):
        day = start + timedelta(days=n)
        limit = Decimal(0) if day in holidays else day_limit(weekly_capacity_hours, day)
        morning = _quarters(limit / 2)
        if part == LeavePart.FULL:
            hours, lo, hi = limit, WORK_START, WORK_END
        elif part == LeavePart.MORNING:
            hours, lo, hi = morning, WORK_START, _HALF_DAY
        elif part == LeavePart.AFTERNOON:
            hours, lo, hi = limit - morning, _HALF_DAY, WORK_END
        else:
            lo, hi = max(start_time, WORK_START), min(end_time, WORK_END)
            lunch = _hours_between(max(lo, LUNCH_START), min(hi, LUNCH_END))
            # In proportion to the person's day, like the halves: a full-time day is 8h.
            hours = min(_quarters((_hours_between(lo, hi) - lunch) * limit / 8), limit)
        result.append(LeaveDay(day, hours, lo, hi) if hours > 0 else LeaveDay(day, Decimal(0)))
    return result


def scale_to_week(full_time_hours: Decimal, weekly_capacity_hours: float | Decimal) -> Decimal:
    """Hours stated for a 40h week, for this person's week, to the nearest 0.25h."""
    return _quarters(full_time_hours * Decimal(str(weekly_capacity_hours)) / FULL_TIME_WEEK)


def pay_earliest(hours: Iterable[Decimal], available: Decimal) -> list[Decimal]:
    """Paid hours of each day: the available hours go to the earliest days, the rest is unpaid."""
    paid = []
    for h in hours:
        paid.append(max(min(h, available), Decimal(0)))
        available -= paid[-1]
    return paid


def week_start(day: date) -> date:
    """The Saturday that starts the timesheet week of this day."""
    return day - timedelta(days=(day.weekday() + 2) % 7)


def policy_hours_for_year(policies: Collection[tuple[date, Decimal]], year: int) -> Decimal:
    """
    Hours of the policy in force on 1 January or, if none, of the first that starts during the year.
    policies are (effective_from, hours a year for a 40h week); 0 when none applies.
    """
    new_year = date(year, 1, 1)
    in_force = [p for p in policies if p[0] <= new_year]
    if in_force:
        return max(in_force)[1]
    return min((p for p in policies if p[0].year == year), default=(new_year, Decimal(0)))[1]
