"""One meeting, read from an .ics file or from Google, in the shape the shared matching rules use (US16, US34)."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone

from icalendar import Calendar, Event, vCalAddress

from app.core.dates import BUSINESS_TZ

ONCE = "once"  # the occurrence of a meeting that does not repeat
TEXT_MAX = 1000
_UNREADABLE = (ValueError, ArithmeticError, AttributeError, TypeError)
_GOOGLE_ANSWERS = {"needsAction": "NEEDS-ACTION"}  # the others are PARTSTAT values in lower case


@dataclass(frozen=True)
class Meeting:
    uid: str
    occurrence: str  # ONCE, or "@" + the original start of one occurrence of a series: moving it changes neither
    start: datetime | None  # UTC; None only with `skip`
    end: datetime | None
    answer: str | None  # the person's PARTSTAT; None = not invited
    cancelled: bool
    title: str
    text: str  # title and description, to find the project; never stored
    skip: str | None = None  # why it can never be working hours: skipped_all_day | skipped_no_end


def storable(obj: dict) -> dict:
    """Drop what PostgreSQL text cannot hold (NUL, half a surrogate pair): one would lose the whole delivery."""
    return {
        k: v.replace("\x00", "").encode(errors="ignore").decode() if isinstance(v, str) else v for k, v in obj.items()
    }


def _utc(value: datetime) -> datetime:
    """
    Calendar instant -> aware UTC. Floating (naive) times are the employee's local time; users have
    no timezone field yet, so every employee is assumed to be in Asia/Colombo (BUSINESS_TZ).
    An unknown TZID also parses as naive and is read the same way.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=BUSINESS_TZ)
    return value.astimezone(timezone.utc)


def _occurrence(original_start: date) -> str:
    # datetime subclasses date: check datetime first. The "@" tells it from the start in keys made before US34.
    return "@" + (_utc(original_start) if isinstance(original_start, datetime) else original_start).isoformat()


def _meeting(start: date, end, *, no_end: bool, **known) -> Meeting | None:
    if not isinstance(start, datetime):
        return Meeting(start=None, end=None, skip="skipped_all_day", **known)
    if no_end:
        return Meeting(start=None, end=None, skip="skipped_no_end", **known)
    if not isinstance(end, datetime) or _utc(end) < _utc(start):
        return None
    _utc(start).astimezone(BUSINESS_TZ)  # year 9999 in UTC has no business day: overflows here, not later
    return Meeting(start=_utc(start), end=_utc(end), **known)


# ---------- .ics files ----------


def _first(value):
    """icalendar returns a list when a property is repeated (two SUMMARY lines): use the first."""
    return value[0] if isinstance(value, list) and value else value


def _uid(ev: Event) -> str:
    return str(_first(ev.get("UID", ""))).strip()


def _from_ics(ev: Event, email: str, repeated: set[str]) -> Meeting | None:
    # Everything read from the untrusted VEVENT stays inside this try: one bad event never aborts the file.
    try:
        uid, start = _uid(ev), ev.start
        if not uid:
            return None
        # ATTENDEE;VALUE=TEXT parses as vText, which iterates as characters: keep real addresses only.
        answer = next(
            (
                str(a.params.get("PARTSTAT", "NEEDS-ACTION")).upper()
                for a in ev.attendees
                if isinstance(a, vCalAddress) and a.email.lower() == email
            ),
            None,
        )
        # The organizer of a meeting they did not list themselves in is taken as attending.
        if answer is None and str(getattr(ev.get("ORGANIZER"), "email", "")).lower() == email:
            answer = "ACCEPTED"
        # shortcut: RRULE is not expanded, only the first occurrence is read, and moving the whole series starts a
        # new meeting; expand with dateutil.rrule if files need recurring meetings (the live calendar has them).
        if "RECURRENCE-ID" in ev:
            occurrence = _occurrence(_first(ev["RECURRENCE-ID"]).dt)
        elif "RRULE" in ev or "RDATE" in ev or uid in repeated:
            occurrence = _occurrence(start)
        else:
            occurrence = ONCE
        title = str(_first(ev.get("SUMMARY", "")))[:TEXT_MAX]
        return _meeting(
            start,
            ev.end,
            # ev.end silently returns start when both DTEND and DURATION are missing.
            no_end="DTEND" not in ev and ev.DURATION is None,
            uid=uid,
            occurrence=occurrence,
            answer=answer,
            cancelled=str(_first(ev.get("STATUS", ""))).upper() == "CANCELLED",
            title=title,
            text=f"{title}\n{_first(ev.get('DESCRIPTION', ''))}",
        )
    except _UNREADABLE:
        # icalendar's InvalidCalendar / IncompleteComponent, a year-1 or year-9999 time overflowing on
        # conversion, or a property of an unexpected type.
        return None


def read_ics(cal: Calendar, email: str) -> list[Meeting | None]:
    """Every meeting of the file; None for one that cannot be read."""
    events = list(cal.events)
    # Some programs write each occurrence as its own event with the same UID and nothing else to tell them apart.
    counts = Counter(_uid(ev) for ev in events if "RECURRENCE-ID" not in ev)
    repeated = {uid for uid, n in counts.items() if n > 1}
    read = [("RECURRENCE-ID" in ev, _from_ics(ev, email, repeated)) for ev in events]
    changed = {(m.uid, m.occurrence) for is_change, m in read if m and is_change}
    # A changed first occurrence replaces what the series itself says about it.
    return [m for is_change, m in read if m is None or is_change or (m.uid, m.occurrence) not in changed]


# ---------- Google Calendar ----------


def _google_time(value: dict) -> date:
    return datetime.fromisoformat(value["dateTime"]) if value.get("dateTime") else date.fromisoformat(value.get("date"))


def from_google(item: dict) -> Meeting | None:
    """One entry of events.list that is not deleted (a deleted one may hold nothing but its id)."""
    try:
        uid, start = item["iCalUID"].strip(), _google_time(item["start"])
        if not uid:
            return None
        guests = item.get("attendees") or []
        me = next((a for a in guests if a.get("self") is True), None)
        if me:
            answer = str(me.get("responseStatus"))
            answer = _GOOGLE_ANSWERS.get(answer, answer.upper())
        elif (guests or item.get("attendeesOmitted") is True) and (item.get("organizer") or {}).get("self") is True:
            answer = "ACCEPTED"
        else:
            answer = None  # also an entry without guests: a private appointment, focus time or out of office
        original = item.get("originalStartTime")
        title = str(item.get("summary") or "")[:TEXT_MAX]
        return _meeting(
            start,
            _google_time(item["end"]),
            no_end=item.get("endTimeUnspecified") is True,
            uid=uid,
            occurrence=_occurrence(_google_time(original)) if original else ONCE,
            answer=answer,
            cancelled=False,
            title=title,
            text=f"{title}\n{item.get('description') or ''}",
        )
    except (*_UNREADABLE, KeyError):
        return None
