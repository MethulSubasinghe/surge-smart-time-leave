"""Read English leave requests without consulting the clock or the database."""

import re
from dataclasses import dataclass
from datetime import date, time, timedelta


@dataclass(frozen=True)
class PhraseResult:
    type: str | None = None
    start: date | None = None
    end: date | None = None
    part: str | None = None
    start_time: time | None = None
    end_time: time | None = None
    question: str | None = None


_TYPES = {
    "annual": r"annual|vacation|holiday|time off",
    "sick": r"sick|ill|unwell|medical|doctor",
    "unpaid": "unpaid",
    "bereavement": r"bereavement|funeral|compassionate",
}
_WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = "january february march april may june july august september october november december".split()
_WEEKDAY = r"mon(?:day)?|tue(?:s|sday)?|wed(?:s|nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?"
_MONTH = "|".join([*_MONTHS, "sept", *(m[:3] for m in _MONTHS)])
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_LINK = r"(?:to|until|-)"
_SHARED = re.compile(rf"\b({_DAY}) *({_LINK}) *({_DAY} (?:of )?(?:{_MONTH})(?: \d{{4}})?)\b")
_DATE = re.compile(
    rf"\b(?:(?P<relative>day after tomorrow|tomorrow|today|next week)"
    rf"|(?P<weekday>(?:next |this )?(?:{_WEEKDAY}))"
    rf"|(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})"
    rf"|(?P<slash>\d{{1,2}}/\d{{1,2}}(?:/\d{{4}})?)"
    rf"|(?P<named>(?:{_DAY} (?:of )?(?:{_MONTH})|(?:{_MONTH}) {_DAY})(?: \d{{4}})?))\b"
)
_CLOCK = re.compile(r"\b(\d{1,2})(?::(\d{2}) ?(am|pm)?| ?(am|pm))\b")
_DURATION = re.compile(r"\bfor (\d+) (?:working )?days?\b")
# The only words that may stand beside a date without changing what it means. Any other word is asked about.
_FILLER = set(
    "a all am an and appointment apply at be book can could day due feel feeling for get going have having "
    "hello hi i i'd i'll i'm in is it leave like may me my need of off on or please request requesting take taking "
    "thank thanks the to visit want whole will would you".split()
)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
_UNDERSTOOD = re.compile(
    rf"\b(?:(?:{'|'.join(_TYPES.values())})(?:'s)?|morning|afternoon|full[ -]day|half(?: a)?[ -]day)\b"
)
_WHEN = "Which exact dates would you like?"
_HOURS = "What start and end times would you like?"


def _expand(match: re.Match[str]) -> str:
    # Both days belong to the stated month, even when the range is reversed.
    suffix = match[3].split(" ", 1)[1]
    return f"{match[1]} {suffix} {match[2]} {match[3]}"


class _AmbiguousDate(ValueError):
    pass


def _calendar_day(day: int, month: int, year: int | None, today: date) -> date:
    if year is not None:
        return date(year, month, day)
    # A date that has just passed is returned as it is, so the caller asks; it is not moved a year ahead.
    earliest = today - timedelta(days=60)
    # A leap day may be several years away.
    for candidate in range(earliest.year, min(today.year + 9, 10000)):
        try:
            result = date(candidate, month, day)
        except ValueError:
            continue
        if result >= earliest:
            return result
    raise ValueError


def _resolve(token: re.Match[str], today: date, anchor: date) -> date:
    value = token[0]
    if token["relative"]:
        offsets = {"today": 0, "tomorrow": 1, "day after tomorrow": 2, "next week": 7 - today.weekday()}
        return today + timedelta(days=offsets[value])
    if token["weekday"]:
        weekday = _WEEKDAYS.index(next(w for w in _WEEKDAYS if w.startswith(value.split()[-1][:3])))
        if value.startswith("next "):
            return today + timedelta(days=7 - today.weekday() + weekday)
        return anchor + timedelta(days=(weekday - anchor.weekday()) % 7)
    if token["iso"]:
        return date.fromisoformat(value)
    numbers = [int(n) for n in re.findall(r"\d+", value)]
    if token["slash"]:
        a, b, *years = numbers
        choices = set()
        for day, month in ((a, b), (b, a)):
            try:
                choices.add(_calendar_day(day, month, years[0] if years else None, today))
            except ValueError:
                continue
        if len(choices) > 1:
            raise _AmbiguousDate
        if not choices:
            raise ValueError
        return choices.pop()
    month = next(i for i, name in enumerate(_MONTHS, 1) if name[:3] in value)
    return _calendar_day(numbers[0], month, numbers[1] if len(numbers) > 1 else None, today)


def _working_end(start: date, count: int) -> date:
    if count < 1:
        raise ValueError
    first = start if start.weekday() < 5 else start + timedelta(days=7 - start.weekday())
    # Skip whole weekends without looping over an untrusted duration.
    weekends = (first.weekday() + count - 1) // 5
    return first + timedelta(days=count - 1 + weekends * 2)


def _dates(text: str, today: date) -> tuple[date | None, date | None, str | None]:
    text = _SHARED.sub(_expand, text)
    tokens = list(_DATE.finditer(text))
    durations = _DURATION.findall(text)
    if not tokens or len(tokens) > 2 or len(durations) > 1:
        return None, None, _WHEN

    check = None
    if len(tokens) == 2:
        left, right = tokens
        if "next week" in (left[0], right[0]):
            return None, None, _WHEN
        gap = text[left.end():right.start()].strip()
        if not gap and bool(left["weekday"]) != bool(right["weekday"]):
            check = tokens.pop(0 if left["weekday"] else 1)
        elif not re.fullmatch(_LINK, gap):
            return None, None, _WHEN

    start = end = None
    try:
        start = _resolve(tokens[0], today, today)
        if check and _resolve(check, today, start).weekday() != start.weekday():
            return None, None, "Which is correct, the weekday or the date?"
        if durations:
            if len(tokens) > 1 or tokens[0][0] == "next week":
                return start, None, _WHEN
            end = _working_end(start, int(durations[0]))
        elif len(tokens) == 2:
            end = _resolve(tokens[1], today, start)
        elif tokens[0][0] == "next week":
            end = start + timedelta(days=4)
        else:
            end = start
    except _AmbiguousDate:
        return start, end, "Which month did you mean for the slash date?"
    except (ValueError, OverflowError):
        return start, end, "What valid date did you mean?"

    if start < today or end < today:
        return start, end, "Which date today or later would you like?"
    if end < start:
        return start, end, "Which date should come first?"
    tail = text[tokens[-1].end():].strip()
    if re.match(r"to\b|until\b|-", tail):
        return start, end, _WHEN
    rest = set(_WORD.findall(_UNDERSTOOD.sub(" ", _DATE.sub(" ", _DURATION.sub(" ", text)))))
    # "from monday" and "to friday" are half of a range unless the other half is there.
    if len(tokens) == 2 or durations:
        rest -= {"from", "to", "until"}
    elif re.search(r"\bto(?: the)?$", text[:tokens[0].start()].strip()):
        return None, None, _WHEN
    if rest - _FILLER:
        return None, None, _WHEN
    return start, end, None


def _clock(match: re.Match[str]) -> time:
    hour = int(match[1])
    period = match[3] or match[4]
    if period:
        if not 1 <= hour <= 12:
            raise ValueError
        hour = hour % 12 + (12 if period == "pm" else 0)
    return time(hour, int(match[2] or 0))


def _part(text: str) -> tuple[str | None, time | None, time | None, str | None]:
    parts = set(re.findall(r"\b(?:morning|afternoon|full(?=[ -]day))\b", text))
    half = re.search(r"\bhalf(?: a)?[ -]day\b", text)
    clocks = list(_CLOCK.finditer(text))
    if len(parts) > 1 or (parts and clocks) or (half and "full" in parts):
        return None, None, None, "Which part of the day would you like?"
    if not clocks:
        if half and not parts:
            return None, None, None, "Would you like the morning or afternoon?"
        return next(iter(parts), "full"), None, None, None

    start = end = None
    try:
        first = clocks[0]
        if len(clocks) == 2 and re.fullmatch(_LINK, text[first.end():clocks[1].start()].strip()):
            start = _clock(first)
            end = _clock(clocks[1])
        elif len(clocks) == 1 and text[:first.start()].endswith("from "):
            start, end = _clock(first), time(17)
        elif len(clocks) == 1 and text[:first.start()].endswith("until "):
            start, end = time(9), _clock(first)
        else:
            return "custom", None, None, _HOURS
    except ValueError:
        return "custom", start, end, _HOURS
    return "custom", start, end, None if start < end else _HOURS


def read_phrase(text: str, today: date) -> PhraseResult:
    """Keep independent form values when one detail needs clarification."""
    if not isinstance(text, str) or not text:
        return PhraseResult(question="What leave would you like and when?")
    if len(text) > 300:
        return PhraseResult(question="Could you shorten your request to 300 characters?")
    text = " ".join(text.casefold().replace(",", " ").replace("–", "-").replace("’", "'").split())
    text = re.sub(r"\bgood (?:morning|afternoon)\b", " ", text)  # a greeting, not a part of the day
    if not text:
        return PhraseResult(question="What leave would you like and when?")
    types = [kind for kind, words in _TYPES.items() if re.search(rf"\b(?:{words})\b", text)]
    kind = types[0] if len(types) == 1 else None
    negation = re.search(r"\b(?:not|except|no|never|excluding|without)\b|n['’]t\b", text)
    if negation:
        # A type stated before an excluded date still applies.
        prefix = text[:negation.start()]
        if kind and not re.search(rf"\b(?:{_TYPES[kind]})\b", prefix):
            kind = None
        return PhraseResult(type=kind, question="What leave would you like and on which dates?")

    part, start_time, end_time, hours_question = _part(text)
    # Remove time connectors so an 'until' cannot also join two dates.
    clock = _CLOCK.pattern
    dates_text = re.sub(rf"\b(?:(?:from|until) )?{clock}(?: *{_LINK} *{clock})?", " ", text)
    start, end, question = _dates(dates_text, today)
    if not question and start != end and part != "full":
        question = "Which single date should these hours apply to?"
    question = question or hours_question
    if not question and not kind:
        question = "Which type of leave would you like?"
    return PhraseResult(kind, start, end, part, start_time, end_time, question)
