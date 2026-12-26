"""US07 approved leave and holidays in the weekly timesheet."""

import time as clock
from concurrent.futures import ThreadPoolExecutor
from datetime import time
from decimal import Decimal

import pytest
from test_timesheet_suggestions import build, commit, hours, jira, meeting
from test_timesheets import FRI, MON, THU, TUE, WED, WEEK, add_line, day_of, lines_on, log, open_week
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, AMARA, DANIEL, ELENA, MAYA, NADIA, SARAH, SECRET, env, needs_postgres,
)

from app.core.events import DomainEvent, event_bus
from app.modules.leave.contracts import TimeOff, leave_contract
from app.modules.leave.models import LeaveHoliday, LeaveRequest
from app.modules.projects.repository import project_repo
from app.modules.timesheets.models import GroupApproval, LeaveEntry, TimesheetLine
from app.modules.timesheets.service import _on_leave_approved, _variance_setting, timesheet_service

NINE, ONE, FIVE = time(9), time(13), time(17)
MORNING = {"start": "09:00:00", "end": "13:00:00"}


def leave(day, hours_, start=NINE, end=FIVE):
    return TimeOff(day, "leave", Decimal(hours_), start, end, "request-1")


def why(day):
    return {i: reason for ids, reason in day.dropped for i in ids}


def holiday(env, day, name="Founders' Day"):
    env.db.add(LeaveHoliday(day=day, name=name))
    env.db.commit()


def take(env, who, start, end=None, approver=SARAH, code="annual", **extra):
    request = env.request(who, code, start, end, **extra)
    resp = env.approve(approver, request)
    assert resp.status_code == 200, resp.text
    return request


def sheet_of(env, who=MAYA):
    return open_week(env.client, env.h(who))


def submit(env, sheet, who=MAYA, **body):
    return env.client.post(f"/api/timesheets/{sheet['id']}/submit", headers=env.h(who), json=body)


def fill(env, sheet, who, day, hours_):
    resp = add_line(env.client, env.h(who), sheet, day, hours_)
    assert resp.status_code == 201, resp.text


def evidence(env, *rows):
    maya, nova = env.uid(MAYA), project_repo.get_by_code(env.db, "TECH-NOVA").id
    added = [log(maya, nova, *args, **kw) for args, kw in rows]
    env.db.add_all(added)
    env.db.commit()
    return [row.id for row in added]


def approvals(env, who):
    return env.client.get("/api/timesheets/approvals", headers=env.h(who)).json()


# ---------- Suggestion builder (pure) ----------


def test_us07_half_day_keeps_the_meeting_on_each_side():
    inside, across = meeting(MON, "10:00", "11:00"), meeting(MON, "12:00", "14:00")
    question, before, after = (
        meeting(MON, "09:00", "09:30", "tentative"), meeting(MON, "08:00", "08:30"), meeting(MON, "15:00", "16:00"))
    mon = build([inside, across, question, before, after], time_off=[leave(MON, 3, NINE, ONE)])[MON]
    assert [(ln.evidence_ids, ln.hours, ln.flags) for ln in mon.lines] == [
        ((before.id,), Decimal("0.5"), ()), ((across.id,), 1, ()), ((after.id,), 1, ())]
    assert (mon.cap_hours, mon.unassigned_hours) == (3, Decimal("0.5"))
    assert why(mon) == {inside.id: "on_leave", question.id: "on_leave"}  # no question about a meeting on leave


def test_us07_ticket_time_and_sessions_lose_only_the_leave():
    in_leave = commit(MON, "10:00")
    mon = build([*jira(MON, "09:00", "15:00", "N-1"), in_leave], time_off=[leave(MON, 3, NINE, ONE)])[MON]
    assert [(ln.source, ln.hours, ln.flags) for ln in mon.lines] == [("jira", 2, ("weak",))]  # 13:00-15:00
    assert why(mon) == {in_leave.id: "on_leave"}
    # The work before a commit made just after the leave started still counts.
    assert [ln.hours for ln in build([commit(MON, "13:15")], time_off=[leave(MON, 3, ONE, FIVE)])[MON].lines] == [
        Decimal("0.25")]  # 12:45-13:00


@pytest.mark.parametrize("kind,reason", [("leave", "on_leave"), ("holiday", "holiday")])
def test_us07_nothing_is_suggested_on_a_full_day_off(kind, reason):
    evening, lunch = commit(TUE, "20:00"), meeting(TUE, "12:00", "13:00")
    block = jira(MON, "15:00", "12:00", "N-1", end_day=WED)
    week = build([evening, lunch, *block], time_off=[TimeOff(TUE, kind, Decimal(6), NINE, FIVE)])
    assert week[TUE].lines == () and week[TUE].cap_hours == week[TUE].unassigned_hours == 0
    assert set(why(week[TUE]).values()) == {reason} and {evening.id, lunch.id} <= set(why(week[TUE]))
    assert hours(week[MON]) == hours(build(block)[MON])  # the other days are as before


def test_us07_two_parts_of_a_day_and_never_below_zero():
    mon = build([commit(MON, "11:00")], time_off=[leave(MON, 4, NINE, ONE), leave(MON, 4, ONE, FIVE)])[MON]
    assert mon.lines == () and mon.cap_hours == 0


# ---------- Contract ----------


def test_us07_time_off_contract(env):
    read = lambda who=MAYA, weekly=30: leave_contract.time_off(
        env.db, user_id=env.uid(who), weekly_capacity_hours=weekly, start=WEEK, end=FRI)
    assert read() == []
    pending = env.request(MAYA, "annual", WED, part="morning")
    assert read() == []  # pending leave changes nothing
    env.approve(SARAH, pending)
    assert read() == [TimeOff(WED, "leave", Decimal(3), NINE, ONE, pending["id"])]
    afternoon = take(env, MAYA, WED, part="afternoon", code="unpaid")
    assert [(o.hours, o.start, o.leave_request_id) for o in read()] == [
        (3, NINE, pending["id"]), (3, ONE, afternoon["id"])]

    env.db.get(LeaveRequest, afternoon["id"]).status = "cancellation_requested"  # valid until the manager agrees
    env.db.commit()
    assert len(read()) == 2

    whole = take(env, MAYA, THU, FRI)
    # Half a day stays half, and a whole day whole, when the weekly hours change after the request.
    assert [(o.day, o.hours) for o in read(weekly=20)] == [(WED, 2), (WED, 2), (THU, 4), (FRI, 4)]
    assert [(o.day, o.hours) for o in read(weekly=40)] == [(WED, 4), (WED, 4), (THU, 8), (FRI, 8)]

    holiday(env, THU)
    holiday(env, WEEK)  # a Saturday has no hours to take off
    assert [(o.day, o.kind, o.leave_request_id) for o in read()][2:] == [
        (THU, "holiday", None), (FRI, "leave", whole["id"])]
    assert [(o.day, o.kind, o.hours) for o in read(DANIEL, 40)] == [(THU, "holiday", 8)]


# ---------- Open sheet ----------


def test_us07_open_sheet_follows_approved_leave(env):
    in_leave, after = evidence(
        env, (("meeting", WED, "10:00"), {"end": "11:00", "response": "accepted"}),
        (("meeting", WED, "14:00"), {"end": "15:00", "response": "accepted"}))
    request = env.request(MAYA, "annual", WED, part="morning")
    sheet = sheet_of(env)
    assert sheet["time_off"] == [] and len(lines_on(sheet, WED)) == 2 and day_of(sheet, WED)["cap_hours"] == 6

    env.approve(SARAH, request)
    sheet = sheet_of(env)
    assert sheet["time_off"] == [{"day": WED.isoformat(), "kind": "leave", "hours": 3.0, **MORNING}]
    assert day_of(sheet, WED) == {
        "day": WED.isoformat(), "cap_hours": 3.0, "total_hours": 1.0, "unassigned_hours": 2.0,
        "overtime_hours": 0.0}
    assert [ln["evidence_ids"] for ln in lines_on(sheet, WED)] == [[after]]
    assert sheet["evidence_notes"][in_leave] == "on_leave"
    assert env.db.query(LeaveEntry).count() == 0  # nothing is copied while the sheet is open (D3)

    over = add_line(env.client, env.h(MAYA), sheet, WED, 2.25)
    assert over.status_code == 422 and "over its 3h cap after leave or a holiday" in over.json()["detail"]
    fill(env, sheet, MAYA, WED, 2)


def test_us07_leave_over_confirmed_lines_flags_the_day_and_deletes_nothing(env):
    evidence(env, (("meeting", WED, "09:00"), {"end": "12:00", "response": "accepted"}))
    sheet = sheet_of(env)
    (line,) = lines_on(sheet, WED)
    env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json={"status": "confirmed"})
    fill(env, sheet, MAYA, WED, 1)
    take(env, MAYA, WED, part="morning")

    sheet = sheet_of(env)
    assert sorted(ln["hours"] for ln in lines_on(sheet, WED)) == [1, 3]
    assert (day_of(sheet, WED)["total_hours"], day_of(sheet, WED)["cap_hours"]) == (4, 3)
    refused = submit(env, sheet, acknowledge_under_cap=True)
    assert refused.status_code == 422
    assert refused.json()["detail"]["days"] == [{"day": WED.isoformat(), "flags": ["over_cap"]}]
    env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json={"hours": 2})
    assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200


def test_us07_half_a_day_stays_half_after_weekly_hours_drop(env):
    take(env, MAYA, WED, part="morning")
    resp = env.client.patch(  # HR's own edit, so the stored request keeps its 3h
        f"/api/users/{env.uid(MAYA)}", headers=env.h(NADIA), json={"weekly_capacity_hours": 20})
    assert resp.status_code == 200, resp.text
    sheet = sheet_of(env)
    assert day_of(sheet, WED)["cap_hours"] == sheet["time_off"][0]["hours"] == 2
    fill(env, sheet, MAYA, WED, 2)


# ---------- Submission ----------


def changed_days(resp):
    assert resp.status_code == 422, resp.text
    return resp.json()["detail"]["days"]


def test_us07_leave_approved_while_the_page_is_open_asks_for_a_reload(env):
    evidence(env, (("meeting", WED, "10:00"), {"end": "11:00", "response": "accepted"}),
             (("commit", TUE, "10:00"), {}))
    request = env.request(MAYA, "annual", WED, part="morning")
    sheet = sheet_of(env)
    env.approve(SARAH, request)
    refused = submit(env, sheet, acknowledge_under_cap=True)
    assert changed_days(refused) == [{"day": WED.isoformat(), "flags": ["leave_changed"]}]
    assert refused.json()["detail"]["message"] == (
        f"Leave or a holiday changed {WED}. Reload the week and check it before submitting.")

    env.db.expire_all()
    assert env.db.query(TimesheetLine).filter_by(day=WED).one().status == "suggested"  # refused, not rebuilt
    assert lines_on(sheet_of(env), WED) == []
    assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200


def test_us07_a_suggestion_partly_inside_new_leave_also_asks_for_a_reload(env):
    evidence(env, (("meeting", WED, "12:00"), {"end": "14:00", "response": "accepted"}))
    sheet = sheet_of(env)
    holiday(env, TUE)
    assert submit(env, sheet).status_code == 422  # short days only: nothing was suggested on the holiday
    take(env, MAYA, WED, part="morning")
    flagged = changed_days(submit(env, sheet, acknowledge_under_cap=True))
    assert flagged == [{"day": WED.isoformat(), "flags": ["leave_changed"]}]
    assert [ln["hours"] for ln in lines_on(sheet_of(env), WED)] == [1]
    assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200


def test_us07_confirmed_and_manual_lines_are_not_asked_about(env):
    evidence(env, (("meeting", WED, "10:00"), {"end": "11:00", "response": "accepted"}))
    sheet = sheet_of(env)
    (line,) = lines_on(sheet, WED)
    env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json={"status": "confirmed"})
    fill(env, sheet, MAYA, WED, 1)
    take(env, MAYA, WED, part="morning")
    assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200


@pytest.mark.parametrize("suggestions_on", [True, False])
def test_us07_no_check_without_time_off_or_with_suggestions_off(env, monkeypatch, suggestions_on):
    evidence(env, (("meeting", WED, "10:00"), {"end": "11:00", "response": "accepted"}))
    sheet = sheet_of(env)
    if not suggestions_on:  # reloading would not change the line then, so asking for it would block forever
        env.client.put("/api/auth/me/privacy", headers=env.h(MAYA), json={"timesheet_suggestions_enabled": False})
        take(env, MAYA, WED, part="morning")
    calls, real = [], timesheet_service._build_week
    monkeypatch.setattr(
        timesheet_service, "_build_week", lambda db, actor, s, *rest: (calls.append(s.status), real(db, actor, s, *rest))[1])
    assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200
    assert calls.count("draft") == 0  # the answer after submission builds the notes as before


def test_us07_week_of_leave_and_a_holiday_needs_no_lines_and_no_tick(env):
    holiday(env, TUE)
    request = take(env, MAYA, MON, FRI)
    sheet = sheet_of(env)
    assert all(d["cap_hours"] == d["unassigned_hours"] == 0 for d in sheet["days"])
    resp = submit(env, sheet)
    assert resp.status_code == 200, resp.text
    assert resp.json()["time_off"] == sheet["time_off"] and len(sheet["time_off"]) == 5

    saved = env.db.query(LeaveEntry).order_by(LeaveEntry.day).all()
    assert [(e.day, e.kind, e.hours, e.leave_request_id) for e in saved] == [
        (d, "holiday", 6, None) if d == TUE else (d, "leave", 6, request["id"]) for d in (MON, TUE, WED, THU, FRI)]
    (step,) = env.db.query(GroupApproval).all()
    assert (step.project_id, step.approver_user_id) == (None, env.uid(SARAH))

    (item,) = approvals(env, SARAH)
    assert item["time_off"] == sheet["time_off"] and item["groups"] == []
    assert set(item["time_off"][0]) == {"day", "kind", "hours", "start", "end"}
    assert "annual" not in str(item).lower() and SECRET not in str(item)


def test_us07_planned_project_hours_still_need_a_reason_in_a_week_of_leave(env):
    env.join("TECH-NOVA", MAYA, planned=12, week=WEEK)
    take(env, MAYA, MON, FRI)
    sheet = sheet_of(env)
    refused = submit(env, sheet)
    assert refused.status_code == 422 and refused.json()["detail"]["days"] == []
    (project,) = refused.json()["detail"]["projects"]
    assert (project["allocated"], project["actual"]) == (12, 0)  # leave is never counted as worked hours
    assert submit(env, sheet, variance_reasons={project["project_id"]: "Away all week"}).status_code == 200
    assert {s.approver_user_id for s in env.db.query(GroupApproval)} == {env.uid(ALEX), env.uid(SARAH)}


def test_us07_leave_approved_after_submission_leaves_the_sheet_identical(env):
    late = evidence(env, (("commit", WED, "10:00"), {}))
    request = env.request(MAYA, "annual", WED, THU)
    assert submit(env, sheet_of(env), acknowledge_under_cap=True).status_code == 200
    before = sheet_of(env)
    seen = approvals(env, ALEX)  # the project manager decides first

    assert env.approve(SARAH, request).status_code == 200
    assert sheet_of(env) == before and before["time_off"] == []
    assert approvals(env, ALEX) == seen and seen[0]["time_off"] == []
    assert late[0] in [i for ln in lines_on(before, WED) for i in ln["evidence_ids"]]

    (note,) = env.notes(NADIA, "timesheets.leave_correction_needed")
    assert note["message"] == (
        "Maya Fernando's leave was approved after the timesheet was submitted. A correction is needed. "
        f"Week of {WEEK}: 12h.")
    assert (note["link"], note["ref_id"]) == ("leave", request["id"])
    assert env.notes(MAYA, "timesheets.leave_correction_needed") == []

    # Returning the sheet makes it live again, and submitting again saves the leave.
    returned = env.client.post(
        f"/api/timesheets/approvals/{seen[0]['id']}/return", headers=env.h(ALEX), json={"reason": "Add the leave"})
    assert returned.status_code == 200, returned.text
    again = sheet_of(env)
    assert [o["day"] for o in again["time_off"]] == [WED.isoformat(), THU.isoformat()] and lines_on(again, WED) == []
    assert submit(env, again, acknowledge_under_cap=True).status_code == 200
    assert env.db.query(LeaveEntry).count() == 2


def test_us07_submitting_again_replaces_the_saved_days(env):
    take(env, MAYA, WED)
    assert submit(env, sheet_of(env), acknowledge_under_cap=True).status_code == 200
    (item,) = approvals(env, SARAH)
    env.client.post(f"/api/timesheets/approvals/{item['id']}/return", headers=env.h(SARAH), json={"reason": "Check"})
    holiday(env, WED)
    assert submit(env, sheet_of(env), acknowledge_under_cap=True).status_code == 200
    env.db.expire_all()
    (entry,) = env.db.query(LeaveEntry).all()
    assert (entry.day, entry.kind, entry.leave_request_id) == (WED, "holiday", None)


def test_us07_hr_is_not_told_when_the_sheet_already_has_the_leave(env):
    request = take(env, MAYA, WED)
    assert submit(env, sheet_of(env), acknowledge_under_cap=True).status_code == 200
    # The approval's event arrives only after a submission that waited for it.
    event_bus.publish(DomainEvent("leave.approved", db=env.db, payload={
        "request_id": request["id"], "user_id": env.uid(MAYA), "user_name": "Maya Fernando",
        "start_date": WED.isoformat(), "end_date": WED.isoformat()}))
    assert env.notes(NADIA, "timesheets.leave_correction_needed") == []


def test_us07_hr_managers_own_correction_goes_to_other_hr_staff(env):
    request = env.request(NADIA, "annual", WED)
    assert submit(env, sheet_of(env, NADIA), NADIA, acknowledge_under_cap=True).status_code == 200
    assert env.approve(ELENA, request).status_code == 200
    assert env.notes(NADIA, "timesheets.leave_correction_needed") == []
    assert len(env.notes(AMARA, "timesheets.leave_correction_needed")) == 1


def test_us07_subscriber_is_registered_once():
    assert event_bus._handlers["leave.approved"].count(_on_leave_approved) == 1


# ---------- Real row locks: PostgreSQL only ----------


@needs_postgres
def test_us07_leave_approved_during_submission_waits_and_tells_hr(env, monkeypatch):
    request, sheet = env.request(MAYA, "annual", WED), sheet_of(env)
    headers = env.h(SARAH)
    env.h(NADIA)
    env.db.commit()
    # Hold the submission between reading the time off and saving it.
    monkeypatch.setattr("app.modules.timesheets.service._variance_setting",
                        lambda *a, **k: (clock.sleep(1.5), _variance_setting(*a, **k))[1])

    def approve():
        clock.sleep(0.5)
        return env.client.post(
            f"/api/leave/requests/{request['id']}/approve", headers=headers, json={"unpaid_hours": 0}).status_code

    with ThreadPoolExecutor(2) as pool:
        submitted = pool.submit(lambda: submit(env, sheet, acknowledge_under_cap=True).status_code)
        approved = pool.submit(approve)
        assert (submitted.result(30), approved.result(30)) == (200, 200)
    assert env.db.query(LeaveEntry).count() == 0
    assert len(env.notes(NADIA, "timesheets.leave_correction_needed")) == 1  # none without the lock
