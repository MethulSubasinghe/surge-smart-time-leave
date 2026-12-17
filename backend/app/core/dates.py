from datetime import date, datetime
from zoneinfo import ZoneInfo


def business_today() -> date:
    # Business dates are Sri Lanka calendar days, not UTC days.
    return datetime.now(ZoneInfo("Asia/Colombo")).date()
