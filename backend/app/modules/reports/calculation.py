"""Pure report arithmetic (US13, US20, US22, US25): no database and no clock."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.core.working_time import day_limit
from app.modules.identity.contracts import EmployeeDTO
from app.modules.leave.contracts import TimeOff

FORMULA_STARTS = "=+-@\uff1d\uff0b\uff0d\uff20"  # the full-width forms too: some spreadsheets read them the same


@dataclass(frozen=True)
class DayCapacity:
    day: date
    scheduled: Decimal
    holiday: Decimal
    leave: Decimal
    pending: Decimal  # waiting for a decision, so never subtracted

    @property
    def available(self) -> Decimal:
        return self.scheduled - self.holiday - self.leave


def capacity_days(person: EmployeeDTO, time_off: Iterable[TimeOff], start: date, end: date) -> list[DayCapacity]:
    """The one place that says what available hours are. Only days from the person's first to last day here."""
    off: dict[tuple[date, str], Decimal] = {}
    for o in time_off:
        off[o.day, o.kind] = off.get((o.day, o.kind), Decimal(0)) + o.hours
    first, last = max(start, person.first_day), min(end, person.last_day or end)
    result = []
    for n in range((last - first).days + 1):
        day = first + timedelta(days=n)
        scheduled = day_limit(person.weekly_capacity_hours, day)
        holiday = off.get((day, "holiday"), Decimal(0))
        leave = min(off.get((day, "leave"), Decimal(0)), scheduled - holiday)  # parts are rounded one by one
        result.append(DayCapacity(day, scheduled, holiday, leave, off.get((day, "pending"), Decimal(0))))
    return result


def utilisation_percent(approved: Decimal, available: Decimal) -> float | None:
    """None = not applicable: there were no available hours. Never capped at 100."""
    if not available:
        return None
    return float((approved * 100 / available).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def csv_cell(value: str | date | Decimal | None) -> str:
    """
    Text of one CSV cell. A spreadsheet runs text that starts with = + - @ as a formula, and some skip blanks or
    invisible characters first, so the first visible character decides. Line breaks become spaces.
    """
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:.2f}"  # hours, never negative
    text = str(value)
    first = next((c for c in text if c.isprintable() and not c.isspace()), "")
    risky = text[:1] in ("\t", "\r", "\n") or (first and first in FORMULA_STARTS)
    return ("'" if risky else "") + " ".join(text.splitlines())
