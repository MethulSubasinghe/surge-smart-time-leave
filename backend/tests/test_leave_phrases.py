from datetime import date, time

import pytest

from app.modules.leave.phrases import PhraseResult, read_phrase

TODAY = date(2026, 12, 23)
THU = date(2026, 12, 24)
FRI = date(2026, 12, 25)
SAT = date(2026, 12, 26)
SUN = date(2026, 12, 27)
MON = date(2026, 12, 28)
TUE = date(2026, 12, 29)
WED = date(2026, 12, 30)
NEW_YEAR = date(2027, 1, 1)
JAN_12 = date(2027, 1, 12)
FEB_13 = date(2027, 2, 13)


@pytest.mark.parametrize(
    "phrase,kind,start,end,part,opening,closing",
    [
        ("annual today", "annual", TODAY, TODAY, "full", None, None),
        ("vacation tomorrow", "annual", THU, THU, "full", None, None),
        ("holiday day after tomorrow", "annual", FRI, FRI, "full", None, None),
        ("I want to take time off this Friday", "annual", FRI, FRI, "full", None, None),
        ("sick wed", "sick", TODAY, TODAY, "full", None, None),
        ("ill this wednesday", "sick", TODAY, TODAY, "full", None, None),
        ("unwell saturday", "sick", SAT, SAT, "full", None, None),
        ("medical Sun", "sick", SUN, SUN, "full", None, None),
        ("doctor's appointment Tues", "sick", TUE, TUE, "full", None, None),
        ("  UnPAID    NeXt\tFri ", "unpaid", NEW_YEAR, NEW_YEAR, "full", None, None),
        ("bereavement next wednesday", "bereavement", WED, WED, "full", None, None),
        ("funeral monday", "bereavement", MON, MON, "full", None, None),
        ("compassionate thu", "bereavement", THU, THU, "full", None, None),
        ("annual vacation 12 January", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual January 12", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual 12th of Jan", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual Jan 12, 2027", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual Tuesday, 12 January 2027", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual 2027-01-12", "annual", JAN_12, JAN_12, "full", None, None),
        ("annual 13/02/2027", "annual", FEB_13, FEB_13, "full", None, None),
        ("annual 02/13/2027", "annual", FEB_13, FEB_13, "full", None, None),
        ("sick 29 Feb", "sick", date(2028, 2, 29), date(2028, 2, 29), "full", None, None),
        ("unpaid from today to Friday", "unpaid", TODAY, FRI, "full", None, None),
        ("holiday next monday to wednesday", "annual", MON, WED, "full", None, None),
        ("holiday Friday - Monday", "annual", FRI, MON, "full", None, None),
        ("holiday tomorrow until Sunday", "annual", THU, SUN, "full", None, None),
        ("annual 12 to 14 January", "annual", JAN_12, date(2027, 1, 14), "full", None, None),
        ("annual 31 Dec to 1 Jan", "annual", date(2026, 12, 31), NEW_YEAR, "full", None, None),
        ("unpaid next week", "unpaid", MON, NEW_YEAR, "full", None, None),
        ("sick for 3 days from monday", "sick", MON, WED, "full", None, None),
        ("sick for 3 days from friday", "sick", FRI, TUE, "full", None, None),
        ("sick for 2 days from sat", "sick", SAT, TUE, "full", None, None),
        ("sick tomorrow morning", "sick", THU, THU, "morning", None, None),
        ("annual half day fri afternoon", "annual", FRI, FRI, "afternoon", None, None),
        ("unpaid today from 2pm", "unpaid", TODAY, TODAY, "custom", time(14), time(17)),
        ("sick tomorrow until 11am", "sick", THU, THU, "custom", time(9), time(11)),
        ("annual mon from 10am to 12pm", "annual", MON, MON, "custom", time(10), time(12)),
        ("medical Fri 10:00-12:00", "sick", FRI, FRI, "custom", time(10), time(12)),
        ("doctor Wed 9:30 am to 1 pm", "sick", TODAY, TODAY, "custom", time(9, 30), time(13)),
    ],
)
def test_form_values(phrase, kind, start, end, part, opening, closing):
    assert read_phrase(phrase, TODAY) == PhraseResult(kind, start, end, part, opening, closing)


@pytest.mark.parametrize(
    "phrase,known",
    [
        ("", {}),
        ("   ", {}),
        ("sick leave", {"type": "sick"}),
        ("tomorrow afternoon", {"type": None, "start": THU, "end": THU, "part": "afternoon"}),
        ("off next Friday afternoon", {"type": None, "start": NEW_YEAR, "end": NEW_YEAR, "part": "afternoon"}),
        ("annual tomorrow for half a day", {"start": THU, "part": None}),
        ("annual 22 dec", {}),
        ("annual 20 december", {}),
        ("annual or unpaid next week", {"type": None, "start": MON, "end": NEW_YEAR}),
        ("a couple of days after the release", {}),
        ("sometime next month", {}),
        ("a few days", {}),
        ("annual early next week", {"type": "annual", "start": None}),
        ("annual 30 February", {"type": "annual"}),
        ("sick 2027-02-29", {}),
        ("annual 01/02/2027 morning", {"type": "annual", "part": "morning"}),
        ("sick 31/04/2027", {}),
        ("annual 22 December 2026", {}),
        ("annual 2026-12-22", {}),
        ("annual 14 to 12 January", {}),
        ("annual next Friday to next Monday", {}),
        ("annual 12 Jan to 30 February", {"start": JAN_12}),
        ("annual mon to wed to fri", {}),
        ("annual monday and Tuesday", {}),
        ("annual not friday", {"type": "annual", "start": None}),
        ("not annual friday", {"type": None}),
        ("annual tomorrow to", {"start": THU}),
        ("annual friday until later", {"start": FRI}),
        ("annual next week except friday", {}),
        ("annual monday 12 january 2027", {}),
        ("annual tomorrow half day", {"part": None, "start": THU, "type": "annual"}),
        ("sick mon to wed morning", {"start": MON, "end": WED, "part": "morning"}),
        ("annual next week from 2pm", {"start": MON, "end": NEW_YEAR, "start_time": time(14)}),
        ("sick today 15:00-12:00", {"part": "custom", "start": TODAY}),
        ("annual tomorrow from 6pm", {"start": THU}),
        ("sick today until 8am", {}),
        ("sick today from 13pm", {}),
        ("sick today 10:00-10:00", {}),
        ("sick today morning or afternoon", {}),
        ("annual today".ljust(301), {}),
    ],
)
def test_one_question_preserves_known_values(phrase, known):
    result = read_phrase(phrase, TODAY)
    assert result.question and result.question.endswith("?") and result.question.count("?") == 1
    for field, value in known.items():
        assert getattr(result, field) == value


@pytest.mark.parametrize(
    "today,phrase,expected",
    [
        (FRI, "annual friday", FRI),
        (FRI, "annual next friday", NEW_YEAR),
        (SUN, "annual next monday", MON),
        (SUN, "annual this friday", NEW_YEAR),
        (date(2026, 12, 31), "annual tomorrow", NEW_YEAR),
    ],
)
def test_calendar_boundary(today, phrase, expected):
    assert read_phrase(phrase, today) == PhraseResult("annual", expected, expected, "full")


def test_question_wording():
    assert "shorten" in read_phrase("x" * 301, TODAY).question
    assert "type" in read_phrase("friday", TODAY).question
    question = read_phrase("annual half day today", TODAY).question
    assert "morning" in question and "afternoon" in question


def test_odd_strings():
    for text in [
        "\0", "😶", "\ud800", "12/" * 100, "-" * 300, "sick 00/00/0000",
        "annual for " + "9" * 260 + " days from mon", "sick today 99:99-99:99",
        "annual 0000-12-01", "annual 0th of May", "annual tomorrow",
    ]:
        for today in (TODAY, date.max):
            assert isinstance(read_phrase(text, today), PhraseResult)


@pytest.mark.parametrize("when", [
    "every friday", "each monday", "last friday", "friday week", "week of 4 january", "2 weeks from monday",
    "the month after 4 january", "the day before 4 january", "next week monday", "monday next week",
    "first monday of january", "the following friday", "friday fortnight", "monday next", "from monday", "to friday",
    "until friday", "tomorrow onwards", "today from noon", "tomorrow for an hour", "friday pm", "friday first half",
    "friday (half)", "friday lunchtime", "quarter day friday", "friday evening", "early next week",
])
def test_words_that_change_the_date_are_asked_about(when):
    assert read_phrase(f"annual leave {when}", date(2026, 12, 23)).question == "Which exact dates would you like?"


def test_polite_wording_is_understood():
    for text in ("Good morning, I'd like to take annual leave on Friday please", "I am on holiday Friday, thank you"):
        assert read_phrase(text, TODAY) == PhraseResult("annual", FRI, FRI, "full")


def test_december_date_said_in_january_is_not_moved_to_next_december():
    assert read_phrase("annual 28 dec", date(2027, 1, 5)).question == "Which date today or later would you like?"
