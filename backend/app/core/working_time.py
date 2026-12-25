"""The working day, shared by timesheets and leave so both use the same daily limit."""

from datetime import date, time
from decimal import Decimal

WORK_START, WORK_END = time(9), time(17)
LUNCH_START, LUNCH_END = time(12), time(12, 30)


def day_limit(weekly_capacity_hours: float | Decimal, day: date) -> Decimal:
    """weekly / 5 on weekdays in whole quarters, floored; weekends 0."""
    if day.weekday() >= 5:
        return Decimal(0)
    return Decimal(int(Decimal(str(weekly_capacity_hours)) * 4 / 5)) / 4
