from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

BUSINESS_TZ = ZoneInfo("Asia/Colombo")


def business_today() -> date:
    # Business dates are Sri Lanka calendar days, not UTC days.
    return datetime.now(BUSINESS_TZ).date()


def business_date(dt: datetime) -> date:
    """Sri Lanka calendar day of an instant; naive values are UTC (how SQLite returns them)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BUSINESS_TZ).date()


def business_day_start(day: date) -> datetime:
    """UTC instant at which a Sri Lanka calendar day begins."""
    return datetime.combine(day, time.min, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
