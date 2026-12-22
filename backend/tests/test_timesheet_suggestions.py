"""Unit tests for the pure suggestion builder (US18, sprint-1-flow-concept.md 5.1 and 6.0)."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import count

from app.core.dates import BUSINESS_TZ
from app.modules.timesheets.suggestions import EvidenceItem, build_suggestions

NOVA, ORBIT = "project-nova", "project-orbit"
WEEK = date(2026, 12, 12)  # Saturday
SAT, MON, TUE, WED, THU, FRI = (WEEK + timedelta(days=n) for n in (0, 2, 3, 4, 5, 6))
_ids = count(1)


def at(day: date, hhmm: str) -> datetime:
    """Colombo wall-clock time, stored as UTC like ActivityLog.occurred_at."""
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)


def commit(day, hhmm, project=NOVA):
    return EvidenceItem(f"c{next(_ids)}", "commit", project, at(day, hhmm))


def meeting(day, start, end, response="accepted", project=NOVA):
    return EvidenceItem(f"m{next(_ids)}", "meeting", project, at(day, start), at(day, end), response)


def jira(day, start, end, key, project=NOVA, end_day=None):
    """In Progress window from start to end (end=None leaves the issue In Progress)."""
    items = [EvidenceItem(f"j{next(_ids)}", "issue_transition", project, at(day, start),
                          ref=key, status_to="In Progress")]
    if end:
        items.append(EvidenceItem(f"j{next(_ids)}", "issue_transition", project, at(end_day or day, end),
                                  ref=key, status_from="In Progress", status_to="Review"))
    return items


def build(items, weekly=30, **kw):
    return build_suggestions(items, week_start=WEEK, weekly_capacity_hours=weekly, **kw)


def hours(day_suggestion):
    return [(ln.project_id, ln.source, ln.hours, ln.flags) for ln in day_suggestion.lines]


def maya_tuesday():
    return [
        meeting(TUE, "14:00", "15:30"),  # "NOVA client call", accepted
        meeting(TUE, "16:00", "16:30", "declined", ORBIT),  # Orbit planning
        *jira(TUE, "09:30", "12:00", "NOVA-2"),
        commit(TUE, "10:15"), commit(TUE, "11:00"), commit(TUE, "11:45"),
        commit(TUE, "12:40"), commit(TUE, "13:20"),  # outside any Jira window
    ]


def test_maya_tuesday_golden():
    tue = build(maya_tuesday())[TUE]
    assert hours(tue) == [
        (NOVA, "calendar", Decimal("1.5"), ()),
        (NOVA, "jira", Decimal("2.5"), ()),  # strong: commits inside
        (NOVA, "github", Decimal("1.25"), ("estimate",)),  # 12:10-13:20 = 1h10
    ]
    assert tue.lines[0].type == "client meeting" and tue.lines[1].type == "development"
    assert sum(ln.hours for ln in tue.lines) == Decimal("5.25")
    assert tue.cap_hours == 6 and tue.unassigned_hours == Decimal("0.75")
    assert len(tue.lines[1].evidence_ids) == 5  # two transitions + three commits


def test_maya_30h_week_table():
    evidence = [
        # Mon: Nova block 9:00-13:30 less lunch = 4h; Orbit session 14:00-15:00 = 1h
        *jira(MON, "09:00", "13:30", "NOVA-1"), commit(MON, "10:00"), commit(MON, "13:00"),
        commit(MON, "14:30", ORBIT), commit(MON, "15:00", ORBIT),
        *maya_tuesday(),
        # Wed: Nova block 2h; Orbit block 1h with no activity (weak)
        *jira(WED, "13:00", "15:00", "NOVA-3"), commit(WED, "14:00"),
        *jira(WED, "15:00", "16:00", "ORB-1", ORBIT),
        # Thu: Nova block 3h; Orbit block 2h
        *jira(THU, "09:00", "12:00", "NOVA-4"), commit(THU, "10:30"),
        *jira(THU, "13:00", "15:00", "ORB-2", ORBIT), commit(THU, "14:00", ORBIT),
        # Fri: Nova block 9:00-13:00 less lunch = 3.5h; Orbit session 14:00-15:30 = 1.5h
        *jira(FRI, "09:00", "13:00", "NOVA-5"), commit(FRI, "11:00"),
        commit(FRI, "14:30", ORBIT), commit(FRI, "15:00", ORBIT), commit(FRI, "15:30", ORBIT),
    ]
    week = build(evidence)
    weekdays = [MON, TUE, WED, THU, FRI]

    table: dict[tuple[str, str], dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for day in weekdays:
        for ln in week[day].lines:
            table[(ln.project_id, ln.type)][day] += ln.hours
    assert [week[d].unassigned_hours for d in weekdays] == [1, Decimal("0.75"), 3, 1, 1]
    assert [(ln.project_id, ln.flags) for ln in week[WED].lines] == [(NOVA, ()), (ORBIT, ("weak",))]
    assert week[SAT].lines == () and week[SAT].unassigned_hours == 0

    # What Maya does on Friday: Tuesday's 0.75h Unassigned goes to Nova development,
    # and her manual lines fill the rest (these never come from the builder).
    table[(NOVA, "development")][TUE] += Decimal("0.75")
    manual = {
        (NOVA, "knowledge transfer"): {WED: 2},
        (ORBIT, "training"): {FRI: 1},
        ("internal", "fire-safety training"): {THU: 1},
        ("internal", "admin"): {MON: 1, WED: 1},
    }
    for key, per_day in manual.items():
        for day, h in per_day.items():
            table[key][day] += h

    row = lambda key: [table[key][d] for d in weekdays]  # noqa: E731
    assert row((NOVA, "development")) == [4, Decimal("4.5"), 2, 3, Decimal("3.5")]
    assert row((NOVA, "client meeting")) == [0, Decimal("1.5"), 0, 0, 0]
    assert row((ORBIT, "development")) == [1, 0, 1, 2, Decimal("1.5")]
    assert sum(row((NOVA, "development"))) == 17
    assert sum(row((ORBIT, "development"))) == Decimal("5.5")
    day_totals = [sum(table[k][d] for k in table) for d in weekdays]
    assert day_totals == [6, 6, 6, 6, 6] and sum(day_totals) == 30


def test_meeting_inside_jira_block_counts_once():
    mon = build([*jira(MON, "09:00", "12:00", "NOVA-1"), meeting(MON, "10:00", "11:00")])[MON]
    assert hours(mon) == [
        (NOVA, "calendar", Decimal("1"), ()),
        (NOVA, "jira", Decimal("2"), ("overlap",)),  # the meeting inside also makes the block strong
    ]


def test_commit_gap_of_exactly_two_hours_splits_the_session():
    split = build([commit(MON, "13:00"), commit(MON, "15:00")])[MON]
    assert [ln.hours for ln in split.lines] == [Decimal("0.5"), Decimal("0.5")]
    joined = build([commit(MON, "13:00"), commit(MON, "14:59")])[MON]
    assert [ln.hours for ln in joined.lines] == [Decimal("2.5")]  # 12:30-14:59 = 149 min


def test_day_over_cap_is_truncated_in_placement_order():
    mon = build([
        meeting(MON, "09:00", "12:00"),
        meeting(MON, "13:00", "17:00", project=ORBIT),
        commit(MON, "18:00"),
    ])[MON]
    assert hours(mon) == [(NOVA, "calendar", Decimal("3"), ()), (ORBIT, "calendar", Decimal("3"), ())]
    assert mon.unassigned_hours == 0


def test_jira_block_loses_lunch_and_time_outside_working_hours():
    week = build([
        *jira(MON, "11:00", "13:00", "NOVA-1"),  # 2h less 30 min lunch
        *jira(TUE, "07:00", "10:00", "NOVA-2"),  # clipped to 09:00
        *jira(WED, "18:00", "20:00", "NOVA-3"),  # entirely after hours
        *jira(THU, "15:00", None, "NOVA-4"),  # still In Progress: ends at now
        *jira(FRI, "16:00", "10:00", "NOVA-5", end_day=FRI + timedelta(days=3)),  # outside the week after Fri
    ], now=at(THU, "17:00"))
    assert hours(week[MON]) == [(NOVA, "jira", Decimal("1.5"), ("weak",))]
    assert hours(week[TUE]) == [(NOVA, "jira", Decimal("1"), ("weak",))]
    assert week[WED].lines == () and week[WED].unassigned_hours == 6
    assert hours(week[THU]) == [(NOVA, "jira", Decimal("2"), ("weak",))]
    assert hours(week[FRI]) == [(NOVA, "jira", Decimal("1"), ("weak",))]


def test_github_session_is_not_lunch_trimmed():
    mon = build([commit(MON, "12:30")])[MON]  # session 12:00-12:30 sits on lunch
    assert hours(mon) == [(NOVA, "github", Decimal("0.5"), ("estimate",))]


def test_weekend_and_empty_days():
    week = build([commit(SAT, "10:00"), meeting(SAT, "10:00", "11:00"), meeting(SAT, "13:00", "14:00", "tentative")])
    assert week[SAT].lines == () and week[SAT].cap_hours == 0 and week[SAT].unassigned_hours == 0
    assert week[MON].lines == () and week[MON].unassigned_hours == 6
    assert sorted(week) == [WEEK + timedelta(days=n) for n in range(7)]


def test_meeting_responses():
    mon = build([
        meeting(MON, "09:00", "10:00", "tentative"),
        meeting(MON, "10:00", "11:00", None),  # no response
        meeting(MON, "11:00", "12:00", "declined"),
        meeting(MON, "13:00", "14:00", "cancelled"),
    ])[MON]
    assert hours(mon) == [
        (NOVA, "calendar", Decimal("1"), ("did_you_attend",)),
        (NOVA, "calendar", Decimal("1"), ("did_you_attend",)),
    ]


def test_overlapping_accepted_meetings_flagged_and_counted_once():
    mon = build([meeting(MON, "10:00", "11:00"), meeting(MON, "10:30", "11:30", project=ORBIT)])[MON]
    assert hours(mon) == [(NOVA, "calendar", Decimal("1"), ()), (ORBIT, "calendar", Decimal("0.5"), ("overlap",))]


def test_evidence_placed_on_internal_suggests_internal_lines():
    # project None = Internal (US16-04); the caller keeps needs_project / ambiguous rows out.
    mon = build([meeting(MON, "10:00", "11:00", project=None), commit(MON, "15:00", project=None)])[MON]
    assert [(ln.project_id, ln.source, ln.hours) for ln in mon.lines] == [
        (None, "calendar", Decimal("1")), (None, "github", Decimal("0.5"))]
    assert mon.unassigned_hours == Decimal("4.5")


def test_activity_proves_and_swallows_only_on_its_own_project():
    # An Orbit commit inside a Nova block neither makes it strong nor vanishes: it forms an Orbit
    # session 09:45-10:15 that loses 10:00-10:15 to the earlier-placed Nova block.
    mon = build([*jira(MON, "10:00", "12:00", "NOVA-1"), commit(MON, "10:15", ORBIT)])[MON]
    assert hours(mon) == [
        (NOVA, "jira", Decimal("2"), ("weak",)),
        (ORBIT, "github", Decimal("0.25"), ("estimate", "overlap")),
    ]


def test_concurrent_issues_pair_by_issue_key():
    # NOVA-1 09:00-12:00 = 3h; NOVA-2 09:30-15:00 less lunch = 5h, of which 09:30-12:00 is already
    # NOVA-1's, so it keeps 12:30-15:00 = 2.5h. Overlap is counted once: 5.5h over two lines.
    mon = build([*jira(MON, "09:00", "12:00", "NOVA-1"), *jira(MON, "09:30", "15:00", "NOVA-2"), commit(MON, "10:00")])[MON]
    assert hours(mon) == [(NOVA, "jira", Decimal("3"), ()), (NOVA, "jira", Decimal("2.5"), ("overlap",))]
    assert mon.unassigned_hours == Decimal("0.5")


def test_tentative_meeting_inside_block_is_still_asked_and_proves_nothing():
    mon = build([*jira(MON, "09:00", "12:00", "NOVA-1"), meeting(MON, "10:00", "11:00", "tentative")])[MON]
    assert hours(mon) == [
        (NOVA, "jira", Decimal("3"), ("weak",)),
        (NOVA, "calendar", Decimal("0"), ("did_you_attend", "overlap")),
    ]
    assert mon.unassigned_hours == 3


def test_two_accepted_meetings_at_the_same_time_both_shown():
    mon = build([meeting(MON, "10:00", "11:00"), meeting(MON, "10:00", "11:00", project=ORBIT)])[MON]
    assert hours(mon) == [(NOVA, "calendar", Decimal("1"), ()), (ORBIT, "calendar", Decimal("0"), ("overlap",))]
    assert mon.unassigned_hours == 5


def test_multi_day_window_is_judged_per_day():
    # Tuesday 09:00-16:00 less lunch is 6.5h, capped at 6h; its only commit is on Monday.
    expected_mon, expected_tue = [(NOVA, "jira", Decimal("2"), ())], [(NOVA, "jira", Decimal("6"), ("weak",))]
    closed = build([*jira(MON, "15:00", "16:00", "NOVA-1", end_day=TUE), commit(MON, "16:00")])
    unclosed = build([*jira(MON, "15:00", None, "NOVA-1"), commit(MON, "16:00")], now=at(TUE, "16:00"))
    for week in (closed, unclosed):
        assert hours(week[MON]) == expected_mon and hours(week[TUE]) == expected_tue
        assert week[WED].lines == ()
    # Default now is Friday 17:00, so an open issue fills every day to the end of the week.
    week = build(jira(THU, "15:00", None, "NOVA-2"))
    assert hours(week[THU]) == [(NOVA, "jira", Decimal("2"), ("weak",))]
    assert hours(week[FRI]) == [(NOVA, "jira", Decimal("6"), ("weak",))]


def test_window_opened_before_the_week_fills_monday():
    week = build(jira(WEEK - timedelta(days=1), "16:00", "11:00", "NOVA-1", end_day=MON))
    assert hours(week[MON]) == [(NOVA, "jira", Decimal("2"), ("weak",))]  # 09:00-11:00
    assert week[SAT].lines == () and week[WEEK + timedelta(days=1)].lines == ()


def test_rounding_tie_goes_up():
    def call(seconds):
        start = at(MON, "10:00")
        return EvidenceItem(f"m{next(_ids)}", "meeting", NOVA, start, start + timedelta(seconds=seconds), "accepted")

    assert hours(build([call(450)])[MON]) == [(NOVA, "calendar", Decimal("0.25"), ())]  # 7m30s
    assert build([call(449)])[MON].lines == ()  # 7m29s


def transition(day, hhmm, key, status_to, project=NOVA, status_from=None, role=None):
    return EvidenceItem(f"j{next(_ids)}", "issue_transition", project, at(day, hhmm), ref=key,
                        status_from=status_from, status_to=status_to, role=role)


def test_reviewer_time_comes_from_activity_not_queue_time():
    # Daniel reviews the PR at 14:40 and moves SCRUM-4 In Review -> Done at 14:45: one session
    # 14:10-14:45 = 35 min -> 0.5h. It holds a GitHub event, so it is labelled "github".
    review = EvidenceItem(f"r{next(_ids)}", "review", NOVA, at(TUE, "14:40"))
    done = transition(TUE, "14:45", "SCRUM-4", "Done")
    tue = build([review, done])[TUE]
    assert hours(tue) == [(NOVA, "github", Decimal("0.5"), ("estimate",))]
    assert tue.lines[0].type == "development" and tue.lines[0].evidence_ids == (review.id, done.id)
    # A status change alone is still a point; with no GitHub event the session is labelled "jira".
    assert hours(build([transition(TUE, "14:45", "SCRUM-4", "Done")])[TUE]) == [
        (NOVA, "jira", Decimal("0.5"), ("estimate",))
    ]


def test_developer_window_closes_at_her_own_next_move():
    # Maya: In Progress 10:00 -> In Review 12:30 = 2h after lunch. Her 12:30 move closes the block and adds
    # no session of its own (were it a point, 12:00-12:30 would be a real 0.5h line); Daniel's 15:00 Done
    # is in his evidence, not hers, so 12:30-15:00 is empty.
    tue = build(jira(TUE, "10:00", "12:30", "SCRUM-4"))[TUE]
    assert hours(tue) == [(NOVA, "jira", Decimal("2"), ("weak",))]
    assert tue.unassigned_hours == 4
    # A later move by Maya herself (In Review -> Done at 15:00) is activity: a separate 0.5h session.
    later = build([*jira(TUE, "10:00", "12:30", "SCRUM-4"), transition(TUE, "15:00", "SCRUM-4", "Done")])[TUE]
    assert hours(later) == [(NOVA, "jira", Decimal("2"), ("weak",)), (NOVA, "jira", Decimal("0.5"), ("estimate",))]
    # A same-project move on another issue inside the block adds no line and does not make it strong.
    other = build([*jira(TUE, "10:00", "12:00", "S-4"), transition(TUE, "11:00", "S-9", "Done")])[TUE]
    assert hours(other) == [(NOVA, "jira", Decimal("2"), ("weak",))]


def test_closer_is_known_by_status_from_even_without_its_opener():
    # The 09:00 "-> In Progress" was more than a week ago and is not loaded: the closer is still no point.
    assert build([transition(TUE, "11:00", "S-4", "Review", status_from="In Progress")])[TUE].lines == ()


def test_hand_back_time_belongs_to_the_assignee():
    # Maya is assignee of SCRUM-4; Daniel reviews. integrations stores Daniel's moves twice: role actor for
    # him, role assignee for her. Maya's own moves are role both.
    k = "SCRUM-4"
    maya = [
        transition(TUE, "10:00", k, "In Progress", status_from="To Do", role="both"),
        transition(TUE, "12:00", k, "In Review", status_from="In Progress", role="both"),
        transition(TUE, "14:45", k, "In Progress", status_from="In Review", role="assignee"),  # Daniel's hand-back
        transition(TUE, "16:30", k, "In Review", status_from="In Progress", role="both"),
        transition(TUE, "17:00", k, "Done", status_from="In Review", role="assignee"),  # Daniel's Done
    ]
    tue = build(maya)[TUE]
    # 10:00-12:00 = 2h and 14:45-16:30 = 1.75h; Daniel's 17:00 Done is not her activity.
    assert hours(tue) == [(NOVA, "jira", Decimal("2"), ("weak",)), (NOVA, "jira", Decimal("1.75"), ("weak",))]
    assert tue.lines[1].evidence_ids == (maya[2].id, maya[3].id)

    review = EvidenceItem(f"r{next(_ids)}", "review", NOVA, at(TUE, "14:30"))
    daniel = [
        review,
        transition(TUE, "14:45", k, "In Progress", status_from="In Review", role="actor"),
        transition(TUE, "17:00", k, "Done", status_from="In Review", role="actor"),
    ]
    # No block: two sessions, 14:00-14:45 with his review (0.75h) and 16:30-17:00 (0.5h, 2h15 later).
    assert hours(build(daniel)[TUE]) == [
        (NOVA, "github", Decimal("0.75"), ("estimate",)), (NOVA, "jira", Decimal("0.5"), ("estimate",)),
    ]
    # Moving someone else's issue out of In Progress is also only a point for the actor.
    out = transition(WED, "11:00", k, "Blocked", status_from="In Progress", role="actor")
    assert hours(build([out])[WED]) == [(NOVA, "jira", Decimal("0.5"), ("estimate",))]


def test_unassigned_issue_moved_by_maya_behaves_as_before():
    # No linked assignee: one row per move with role both, the same result as rows with no role at all.
    k = "SCRUM-7"
    rows = [transition(TUE, "10:00", k, "In Progress", status_from="To Do", role="both"),
            transition(TUE, "12:00", k, "Done", status_from="In Progress", role="both")]
    plain = [transition(TUE, "10:00", k, "In Progress", status_from="To Do"),
             transition(TUE, "12:00", k, "Done", status_from="In Progress")]
    assert hours(build(rows)[TUE]) == hours(build(plain)[TUE]) == [(NOVA, "jira", Decimal("2"), ("weak",))]


def test_reassignment_while_in_progress_hands_the_window_over():
    # SCRUM-8 In Progress for Maya Mon 10:00; reassigned to Liam Mon 11:00 with no status change; Liam moves it
    # to Review Wed 12:00. integrations stores the reassignment as two assignee rows (Maya's closer, Liam's opener).
    k = "SCRUM-8"
    maya = [transition(MON, "10:00", k, "In Progress", status_from="To Do", role="both"),
            transition(MON, "11:00", k, None, status_from="In Progress", role="assignee")]
    maya_week = build(maya)
    assert hours(maya_week[MON]) == [(NOVA, "jira", Decimal("1"), ("weak",))]
    assert all(maya_week[d].lines == () for d in (TUE, WED, THU, FRI))

    liam = [transition(MON, "11:00", k, "In Progress", role="assignee"),
            transition(WED, "12:00", k, "Review", status_from="In Progress", role="both")]
    liam_week = build(liam)
    # Mon 11:00-17:00 less lunch = 5.5h; Tue 7.5h capped at 6h; Wed 09:00-12:00 = 3h. No activity inside: weak.
    assert [hours(liam_week[d]) for d in (MON, TUE, WED)] == [
        [(NOVA, "jira", Decimal(h), ("weak",))] for h in ("5.5", "6", "3")
    ]
    assert liam_week[THU].lines == ()


def test_dropped_evidence_says_why():
    def why(items, day=TUE, **kw):
        return [reason for _, reason in build(items, **kw)[day].dropped]

    seconds = [EvidenceItem("o", "issue_transition", NOVA, at(TUE, "14:00"), ref="N-1", status_to="In Progress"),
               EvidenceItem("c", "issue_transition", NOVA, at(TUE, "14:00") + timedelta(seconds=2), ref="N-1",
                            status_from="In Progress", status_to="In Review")]
    assert build(seconds)[TUE].dropped == ((("o", "c"), "too_short"),) and build(seconds)[TUE].lines == ()
    assert why(jira(TUE, "12:05", "12:08", "N-1")) == ["outside_hours"]  # lunch
    assert why(jira(TUE, "18:00", "19:00", "N-1")) == ["outside_hours"]
    assert why([meeting(TUE, "10:00", "11:00"), *jira(TUE, "10:00", "11:00", "N-1")]) == ["overlap"]
    assert why([meeting(TUE, "08:00", "14:00"), *jira(TUE, "15:00", "16:00", "N-1")]) == ["day_full"]
    assert why([commit(SAT, "10:00")], day=SAT) == ["weekend"]
    assert why([meeting(TUE, "08:00", "14:00"), *seconds]) == ["too_short"]  # not "day full"
    tuesday = build(maya_tuesday())[TUE]  # commits inside the block sit on the Jira line
    assert {i for ids, _ in tuesday.dropped for i in ids} <= {i for ln in tuesday.lines for i in ln.evidence_ids}
    evening = [*jira(TUE, "10:00", "10:00", "N-1", end_day=WED), commit(TUE, "20:00")]
    assert build(evening)[TUE].dropped == (((evening[-1].id,), "in_block"),)
