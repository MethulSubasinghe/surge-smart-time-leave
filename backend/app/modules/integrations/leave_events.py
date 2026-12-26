"""Approved leave as entries of the person's own Google Calendar (US24): no database and no Google call."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from app.core.dates import BUSINESS_TZ
from app.core.working_time import WORK_END, WORK_START
from app.modules.integrations.calendar_events import UNREADABLE, google_time
from app.modules.leave.contracts import TimeOff

TITLE = "Out of office"
# Google allows 0-9 and a-v. The prefix, the request's uuid and the first day: a repeat has the same id.
# Neutral words in both: others may see the id of an entry that only shows them "busy".
_PREFIX = "event"
_OWN_ID = re.compile(_PREFIX + r"[0-9a-f]{32}[0-9]{8}")
OWNER_KEY = "entryOwner"  # private property of our entries, so they can be listed without reading any other


def is_leave_event(value) -> bool:
    """An id or iCalendar UID of ours, also with the ending Google adds for a UID or for one occurrence."""
    return isinstance(value, str) and _OWN_ID.match(value) is not None


def is_own_id(value) -> bool:
    """Exactly an id we made: only such an entry may be changed or deleted."""
    return isinstance(value, str) and _OWN_ID.fullmatch(value) is not None


def request_part(event_id: str) -> str:
    """The same for every entry of one leave request."""
    return event_id[:-8]


@dataclass(frozen=True)
class LeaveEvent:
    """Whole days in a row, or one part of a day."""

    request_id: str
    first: date
    last: date
    start: time
    end: time

    @property
    def event_id(self) -> str:
        return f"{_PREFIX}{self.request_id.replace('-', '')}{self.first:%Y%m%d}"

    @property
    def whole_days(self) -> bool:
        return (self.start, self.end) == (WORK_START, WORK_END)

    def body(self, owner: str) -> dict:
        if self.whole_days:
            start, end = {"date": self.first.isoformat()}, {"date": (self.last + timedelta(days=1)).isoformat()}
        else:
            start, end = (
                {"dateTime": datetime.combine(self.first, t, tzinfo=BUSINESS_TZ).isoformat()}
                for t in (self.start, self.end))
        return {
            "id": self.event_id, "status": "confirmed", "summary": TITLE, "start": start, "end": end,
            # Others who may see this calendar see "busy" at this time and nothing else, not even the title.
            "visibility": "private", "transparency": "opaque",
            "reminders": {"useDefault": False},
            "extendedProperties": {"private": {OWNER_KEY: owner}},
        }

    def changes(self, owner: str) -> dict:
        """To put an entry right with PATCH: notes, colour, guests and reminders are not named, so Google keeps them."""
        body = self.body(owner)
        del body["id"], body["reminders"]
        for key in ("start", "end"):  # null removes the other way to say when
            body[key] = {"date": None, "dateTime": None, "timeZone": None, **body[key]}
        return {**body, "recurrence": None}

    def matches(self, item: dict) -> bool:
        """Whether Google still shows what we wrote; colour, notes, guests and reminders are the person's own."""
        body = self.body("")
        try:
            same_time = all(google_time(item[k]) == google_time(body[k]) for k in ("start", "end"))
        except (*UNREADABLE, KeyError):
            return False
        return (
            same_time and "recurrence" not in item and item.get("transparency", "opaque") == "opaque"
            and all(item.get(k) == body[k] for k in ("status", "summary", "visibility")))


def leave_events(time_off: Iterable[TimeOff]) -> dict[str, LeaveEvent]:
    """
    One entry for each run of whole days of a request, one for each part of a day, by event id. Weekends,
    holidays and days HR removed are not in time_off, so they end a run.
    """
    runs: list[LeaveEvent] = []
    for off in sorted((o for o in time_off if o.kind == "leave"), key=lambda o: (o.leave_request_id, o.day)):
        event = LeaveEvent(off.leave_request_id, off.day, off.day, off.start, off.end)
        before = runs[-1] if runs else None
        if (
            before and before.request_id == event.request_id and before.whole_days and event.whole_days
            and before.last + timedelta(days=1) == event.first
        ):
            runs[-1] = replace(before, last=event.last)
        else:
            runs.append(event)
    return {event.event_id: event for event in runs}
