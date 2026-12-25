"""US12 cancel approved leave; HR corrections of past days and submitted weeks."""

import time as clock
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from test_timesheets import FRI, MON, THU, TUE, WED, WEEK
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, AMARA, DANIEL, ELENA, MAYA, NADIA, SARAH, SECRET, TODAY, _both, _deactivate, _over_balance, _replace_sarah,
    env, needs_postgres,
)
from test_us07_leave_in_timesheet import approvals, evidence, holiday, sheet_of, submit, take

from app.core.events import event_bus
from app.modules.identity.models import SecurityAuditLog
from app.modules.leave.contracts import leave_contract
from app.modules.leave.models import LeaveCancellation, LeavePaidException, LeaveRequest, LeaveRequestDay
from app.modules.leave.repository import leave_repo
from app.modules.leave.service import leave_service
from app.modules.notifications.models import Notification
from app.modules.projects.repository import project_repo
from app.modules.timesheets import service as timesheets
from app.modules.timesheets.models import GroupApproval, LeaveEntry, Timesheet
from app.modules.timesheets.repository import timesheet_repo

JAN = date(2027, 1, 11)  # a Monday, in a week without a timesheet
WHY = "Private: she was in hospital"
URL = "/api/timesheets/leave-corrections"


@pytest.fixture(autouse=True)
def _pin_today(monkeypatch):
    monkeypatch.setattr("app.modules.timesheets.router.business_today", lambda: TODAY)


def cancel(env, request, who=DANIEL, **body):
    return env.act(who, request, "cancel", **body)


def decide(env, request, approve, who=SARAH, **body):
    return env.act(who, request, "cancellation", approve=approve, **body)


def correct(env, request, action, who=NADIA, reason=WHY, **body):
    return env.client.post(
        URL, headers=env.h(who), json={"leave_request_id": request["id"], "action": action, "reason": reason, **body})


def needed(env, who=NADIA):
    resp = env.client.get(URL, headers=env.h(who))
    assert resp.status_code == 200, resp.text
    return resp.json()


def status_of(env, request):
    env.db.expire_all()
    return env.db.get(LeaveRequest, request["id"]).status


def submitted(env, who=MAYA):
    resp = submit(env, sheet_of(env, who), who, acknowledge_under_cap=True)
    assert resp.status_code == 200, resp.text
    return resp.json()


def approve_sheet(env, who):
    (item,) = approvals(env, who)
    resp = env.client.post(f"/api/timesheets/approvals/{item['id']}/approve", headers=env.h(who))
    assert resp.status_code == 200, resp.text


def refused(resp, code, text):
    assert resp.status_code == code and text in resp.text, resp.text


# ---------- The employee asks, the approver decides ----------


def test_us12_leave_stays_valid_until_the_approver_agrees(env):
    r = take(env, DANIEL, JAN, JAN + timedelta(days=1))
    asked = cancel(env, r, reason="Trip moved")
    assert asked.status_code == 200, asked.text
    assert asked.json()["status"] == "cancellation_requested" and asked.json()["can_withdraw"] is False
    assert (asked.json()["cancellation"]["reason"], asked.json()["cancellation"]["approved"]) == ("Trip moved", None)
    assert env.annual(DANIEL)["used_hours"] == 16  # nothing given back yet

    (item,) = env.waiting(SARAH)
    assert (item["id"], item["stage"], item["reason"], item["cancellation_reason"]) == (
        r["id"], "cancellation", SECRET, "Trip moved")
    assert (item["total_hours"], item["paid_hours"], item["unpaid_hours"], item["can_keep_paid"]) == (16, 16, 0, False)
    assert item["balances"] == [{"year": 2027, "before_hours": 96, "after_hours": 112}]
    assert env.waiting(ELENA) == env.waiting(NADIA) == []

    assert decide(env, r, True).json() == {"id": r["id"], "status": "cancelled"}
    assert (env.annual(DANIEL)["used_hours"], env.annual(DANIEL)["available_hours"]) == (0, 112)
    assert env.waiting(SARAH) == []
    (note,) = env.notes(DANIEL, "leave.cancelled")
    assert note["message"] == "Your leave from 2027-01-11 to 2027-01-12 was cancelled." and note["link"] == "leave"
    env.request(DANIEL, "annual", JAN)  # the days are free again


def test_us12_cancelling_twice_and_deciding_twice(env):
    r = take(env, DANIEL, JAN)
    assert decide(env, r, True).status_code == 409  # nothing was asked
    assert cancel(env, r).status_code == 200
    assert cancel(env, r).status_code == 409
    assert env.approve(SARAH, r).status_code == 409 and env.act(DANIEL, r, "withdraw").status_code == 409
    assert decide(env, r, True).status_code == 200
    for again in (decide(env, r, True), decide(env, r, False, reason="Too late"), cancel(env, r)):
        assert again.status_code == 409
    assert env.annual(DANIEL)["available_hours"] == 112
    assert env.db.query(SecurityAuditLog).filter_by(event_type="leave.cancelled").count() == 1


def test_us12_refusal_needs_a_reason_keeps_the_leave_and_may_be_asked_again(env):
    r = take(env, DANIEL, JAN)
    cancel(env, r)
    assert decide(env, r, False).status_code == 422
    assert decide(env, r, False, reason="Cover is booked").json()["status"] == "approved"
    (mine,) = env.mine(DANIEL)
    assert (mine["cancellation"]["approved"], mine["cancellation"]["decision_reason"]) == (False, "Cover is booked")
    assert env.annual(DANIEL)["used_hours"] == 8

    assert cancel(env, r).status_code == 200  # a second round notifies again and keeps the first as history
    assert len(env.notes(SARAH, "leave.cancellation_requested")) == 2
    assert decide(env, r, False, reason="Still booked").status_code == 200
    assert len(env.notes(DANIEL, "leave.cancellation_refused")) == 2
    assert env.db.query(LeaveCancellation).count() == 2


def test_us12_who_may_ask_and_decide(env):
    r = take(env, DANIEL, JAN)
    for who in (MAYA, SARAH, NADIA):
        assert cancel(env, r, who).status_code == 403
    cancel(env, r)
    for who in (DANIEL, MAYA, ALEX, NADIA, ELENA):
        assert decide(env, r, True, who).status_code == 403
    assert env.act(DANIEL, {"id": "nope"}, "cancel").status_code == 404
    pending = env.request(DANIEL, "annual", JAN + timedelta(days=1))
    refused(cancel(env, pending), 409, "Withdraw")
    assert status_of(env, r) == "cancellation_requested"


@pytest.mark.parametrize("start,end", [(TODAY, TODAY), (TODAY, TODAY + timedelta(days=1))])
def test_us12_leave_that_has_started_needs_hr(env, start, end):
    r = take(env, DANIEL, start, end)
    refused(cancel(env, r), 409, "HR must correct it")
    assert status_of(env, r) == "approved"


def test_us12_leave_in_a_submitted_week_needs_hr(env):
    r, later = take(env, MAYA, WED), take(env, MAYA, JAN)
    submitted(env)
    refused(cancel(env, r, MAYA), 409, "HR must correct it")
    assert cancel(env, later, MAYA).status_code == 200  # another week
    assert len(sheet_of(env)["time_off"]) == 1


@pytest.mark.parametrize("change", ["submitted", "started"])
def test_us12_agreement_checks_the_date_and_the_week_again(env, monkeypatch, change):
    r = take(env, MAYA, WED)
    cancel(env, r, MAYA)
    if change == "submitted":
        assert len(submitted(env)["time_off"]) == 1  # still valid, so it is saved with the sheet
    else:
        monkeypatch.setattr("app.modules.leave.router.business_today", lambda: WED)
    refused(decide(env, r, True), 409, "HR must correct it")
    assert status_of(env, r) == "cancellation_requested"
    assert decide(env, r, False, reason="Ask HR").json()["status"] == "approved"


def test_us12_a_cancellation_follows_the_current_approver(env):
    r = take(env, DANIEL, JAN)
    cancel(env, r)
    _replace_sarah(env)
    env.waiting(ALEX)
    env.db.expire_all()
    assert env.db.query(LeaveCancellation).one().approver_id == env.uid(ALEX)
    (row,) = env.client.get("/api/leave/requests", headers=env.h(NADIA)).json()
    assert (row["approver_name"], row["approver_active"]) == ("Sarah Chen", True)  # she approved the leave
    assert env.mine(DANIEL)[0]["cancellation"]["approver_name"] == "Alex Rivera"
    assert decide(env, r, True).status_code == 403
    assert env.waiting(SARAH) == [] and [w["stage"] for w in env.waiting(ALEX)] == ["cancellation"]
    assert len(env.notes(ALEX, "leave.cancellation_requested")) == 1 and env.notes(ALEX, "leave.requested") == []
    assert decide(env, r, False, ALEX, reason="Cover is booked").status_code == 200
    assert decide(env, r, True, ALEX).status_code == 409  # not 403: he decided it
    (mine,) = env.mine(DANIEL)
    assert (mine["approver_name"], mine["cancellation"]["approver_name"]) == ("Sarah Chen", "Alex Rivera")
    cancel(env, r)
    assert decide(env, r, True, ALEX).status_code == 200
    env.db.expire_all()
    assert env.db.get(LeaveRequest, r["id"]).approver_id == env.uid(SARAH)


def test_us12_a_cancellation_moves_when_the_manager_leaves(env):
    r = take(env, DANIEL, JAN)
    cancel(env, r)
    _deactivate(env, SARAH)
    assert len(env.notes(ELENA, "leave.cancellation_requested")) == 1
    assert decide(env, r, True, ELENA).status_code == 200


def test_us12_no_registered_week_guard_changes_nothing(env, monkeypatch):
    assert leave_service.week_guard is timesheets._in_locked_week  # registered by importing timesheets
    r = take(env, DANIEL, JAN)
    monkeypatch.setattr(leave_service, "week_guard", None)
    with pytest.raises(RuntimeError):
        cancel(env, r)
    assert status_of(env, r) == "approved" and env.db.query(LeaveCancellation).count() == 0


def test_us12_leave_kept_paid_above_the_balance(env):
    r = _over_balance(env)  # 24h: 12h from the balance, 12h above it
    env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12)
    cancel(env, r)
    (item,) = env.waiting(SARAH)
    assert (item["paid_hours"], item["unpaid_hours"]) == (24, 0)
    assert item["balances"] == [{"year": 2027, "before_hours": 0, "after_hours": 12}]  # only what the balance gave
    decide(env, r, True)
    assert env.annual(DANIEL)["available_hours"] == 12


# ---------- HR corrections ----------


def test_us12_correcting_an_approved_sheet_needs_both_approvals_again(env):
    evidence(env, (("commit", MON, "10:00"), {}))
    r = take(env, MAYA, WED, THU)
    submitted(env)
    approve_sheet(env, ALEX)
    approve_sheet(env, SARAH)
    assert sheet_of(env)["status"] == "approved"

    resp = correct(env, r, "cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"leave_request_id": r["id"], "action": "cancel", "returned_weeks": [WEEK.isoformat()]}
    sheet = sheet_of(env)
    assert (sheet["status"], sheet["return_reason"], sheet["time_off"]) == ("returned", WHY, [])
    (mine,) = env.mine(MAYA)
    assert (mine["status"], mine["decision_reason"], mine["cancellation"]) == ("cancelled", WHY, None)
    assert env.annual(MAYA, 2026)["used_hours"] == 0
    assert {s.decision for s in env.db.query(GroupApproval)} == {"superseded"}

    (note,) = env.notes(MAYA, "timesheets.leave_corrected")
    assert note["message"] == (f"Check and submit again your timesheet for the week of {WEEK}. "
                               f"HR cancelled your leave from {WED} to {THU}.")
    assert note["link"] == "timesheet"
    (note,) = env.notes(ALEX, "timesheets.leave_corrected")
    assert note["message"] == (f"HR returned Maya Fernando's timesheet for a correction: week of {WEEK}, 12h more for "
                               "work. It needs your approval again once it is resubmitted.")
    assert env.notes(SARAH, "timesheets.leave_corrected") == []

    submitted(env)
    assert approvals(env, SARAH) == []  # not before the project manager
    approve_sheet(env, ALEX)
    approve_sheet(env, SARAH)
    assert sheet_of(env)["status"] == "approved" and env.db.query(LeaveEntry).count() == 0

    refused(correct(env, r, "cancel"), 409, "Only approved leave")
    assert sheet_of(env)["status"] == "approved"


def test_us12_removing_days_keeps_the_others(env):
    r = take(env, MAYA, MON, FRI)
    submitted(env)
    resp = correct(env, r, "remove_days", days=[TUE.isoformat(), THU.isoformat()])
    assert resp.status_code == 200, resp.text
    (mine,) = env.mine(MAYA)
    assert (mine["status"], mine["start_date"], mine["end_date"]) == ("approved", MON.isoformat(), FRI.isoformat())
    assert [d["hours"] for d in mine["days"]] == [6, 0, 6, 0, 6] and mine["days"][1]["start_time"] is None
    assert env.annual(MAYA, 2026)["used_hours"] == 18
    assert [o["day"] for o in sheet_of(env)["time_off"]] == [d.isoformat() for d in (MON, WED, FRI)]
    (note,) = env.notes(MAYA, "timesheets.leave_corrected")
    assert f"HR removed {TUE}, {THU} from your leave from {MON} to {FRI}." in note["message"]

    refused(correct(env, r, "remove_days", days=[TUE.isoformat()]), 409, "no leave to remove")
    refused(correct(env, r, "remove_days", days=[(MON + timedelta(days=7)).isoformat()]), 422, "only days of this leave")
    refused(correct(env, r, "remove_days", days=[d.isoformat() for d in (MON, WED, FRI)]), 422, "Cancel the whole")
    # The sheet is open now, so a second correction changes only the leave, and still tells the employee.
    assert correct(env, r, "remove_days", days=[WED.isoformat()]).json()["returned_weeks"] == []
    assert len(env.notes(MAYA, "timesheets.leave_corrected")) == 2
    env.request(MAYA, "unpaid", THU)  # a removed day can be asked for again


def _day_split(env, who):
    return [(d["paid_hours"], d["unpaid_hours"]) for d in env.mine(who)[0]["days"]]


def test_us12_freed_paid_hours_first_pay_the_days_that_stay(env):
    env.adjust(DANIEL, -100, year=2026)  # 12h left
    r = take(env, DANIEL, MON, WED)
    assert _day_split(env, DANIEL) == [(8, 0), (4, 4), (0, 8)]
    assert correct(env, r, "remove_days", days=[MON.isoformat()]).status_code == 200
    assert _day_split(env, DANIEL) == [(0, 0), (8, 0), (4, 4)]
    assert env.annual(DANIEL, 2026)["available_hours"] == 0


def test_us12_only_the_hours_this_request_freed_are_used(env):
    env.adjust(DANIEL, -100, year=2026)
    r = take(env, DANIEL, MON, WED)
    env.adjust(DANIEL, 16, year=2026)  # new balance, which other requests may claim
    correct(env, r, "remove_days", days=[TUE.isoformat()])  # 4h paid, 4h unpaid
    assert _day_split(env, DANIEL) == [(8, 0), (0, 0), (4, 4)]
    assert env.annual(DANIEL, 2026)["available_hours"] == 16


def test_us12_freed_hours_stay_within_the_limit_of_one_request(env):
    r = take(env, MAYA, MON, FRI, code="bereavement")  # 30h asked, at most 18h paid
    assert _day_split(env, MAYA) == [(6, 0)] * 3 + [(0, 6)] * 2
    correct(env, r, "remove_days", days=[TUE.isoformat()])
    assert _day_split(env, MAYA) == [(6, 0), (0, 0), (6, 0), (6, 0), (0, 6)]


def test_us12_freed_hours_stay_in_the_year_that_gave_them(env, monkeypatch):
    env.adjust(DANIEL, -108, year=2027)  # 4h left in 2027, plenty in 2026
    r = take(env, DANIEL, date(2026, 12, 31), date(2027, 1, 4))  # Thu, Fri, weekend, Mon
    assert _day_split(env, DANIEL) == [(8, 0), (4, 4), (0, 0), (0, 0), (0, 8)]
    monkeypatch.setattr("app.modules.timesheets.router.business_today", lambda: date(2027, 1, 4))
    correct(env, r, "remove_days", days=["2026-12-31"])
    assert _day_split(env, DANIEL) == [(0, 0), (4, 4), (0, 0), (0, 0), (0, 8)]
    correct(env, r, "remove_days", days=["2027-01-01"])
    assert _day_split(env, DANIEL)[-1] == (4, 4)


def test_us12_removing_days_of_leave_kept_paid(env):
    env.adjust(DANIEL, -100, year=2026)  # 12h left
    r = env.request(DANIEL, "annual", MON, WED)
    env.approve(SARAH, r, keep_paid=True, paid_reason="Long service")
    env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12)
    assert correct(env, r, "remove_days", days=[TUE.isoformat()]).status_code == 200  # 4h from the balance, 4h above
    (mine,) = env.mine(DANIEL)
    assert (mine["paid_hours"], mine["unpaid_hours"], mine["paid_exception"]["hours"]) == (16, 0, 4)
    assert env.annual(DANIEL, 2026)["available_hours"] == 0
    assert correct(env, r, "remove_days", days=[WED.isoformat()]).status_code == 200
    env.db.expire_all()
    assert env.db.query(LeavePaidException).one().hours == 0 and env.annual(DANIEL, 2026)["available_hours"] == 4


# ---------- Project managers whose hours changed ----------


def test_us12_an_agreed_cancellation_tells_managers_who_planned_hours(env):
    env.join("TECH-NOVA", DANIEL, planned=20)  # the week of 11 January, and only that one
    holiday(env, JAN + timedelta(days=1))
    r = env.request(DANIEL, "sick", JAN, JAN + timedelta(days=9))
    holiday(env, JAN + timedelta(days=2))  # added after the request: this day gives no hours back
    env.approve(SARAH, r)
    cancel(env, r)
    decide(env, r, False, reason="Not yet")
    assert env.notes(ALEX, "leave.hours_freed") == []
    cancel(env, r)
    decide(env, r, True)
    (note,) = env.notes(ALEX, "leave.hours_freed")
    assert (note["message"], note["link"]) == (
        "Daniel Okafor's hours changed: week of 2027-01-09, 24h more for work.", "planning")
    assert env.notes(DANIEL, "leave.hours_freed") == []


def test_us12_a_correction_in_an_open_week_tells_managers_who_planned_hours(env):
    env.join("TECH-NOVA", MAYA, planned=12, week=WEEK)
    r = take(env, MAYA, MON, WED)
    correct(env, r, "remove_days", days=[TUE.isoformat()])
    (note,) = env.notes(ALEX, "timesheets.leave_corrected")
    assert (note["message"], note["link"]) == (
        f"Maya Fernando's hours changed: week of {WEEK}, 6h more for work.", "planning")
    correct(env, r, "cancel")
    assert len(env.notes(ALEX, "timesheets.leave_corrected")) == 2  # one for each correction
    assert "12h more" in env.notes(ALEX, "timesheets.leave_corrected")[0]["message"] + env.notes(
        ALEX, "timesheets.leave_corrected")[1]["message"]


def test_us12_the_manager_of_a_closed_project_is_not_told(env):
    env.join("TECH-NOVA", DANIEL, planned=20)
    r = take(env, DANIEL, JAN)
    project_repo.get_by_code(env.db, "TECH-NOVA").status = "closed"
    env.db.commit()
    cancel(env, r)
    assert decide(env, r, True).status_code == 200
    assert env.notes(ALEX, "leave.hours_freed") == []


def test_us12_a_returned_and_an_open_week_make_one_message(env):
    evidence(env, (("commit", MON, "10:00"), {}))
    later = WEEK + timedelta(days=7)
    env.join("TECH-NOVA", MAYA, planned=6, week=later)
    r = take(env, MAYA, FRI, later + timedelta(days=2))  # Friday and Monday
    submitted(env)
    assert correct(env, r, "cancel").json()["returned_weeks"] == [WEEK.isoformat()]
    (note,) = env.notes(ALEX, "timesheets.leave_corrected")
    assert note["message"] == (
        f"HR returned Maya Fernando's timesheet for a correction: week of {WEEK}, 6h more for work. It needs your "
        f"approval again once it is resubmitted. Maya Fernando's hours changed: week of {later}, 6h more for work.")
    assert note["link"] == "approvals" and env.notes(ALEX, "leave.hours_freed") == []


def test_us12_two_weeks_only_the_affected_sheet_is_returned(env, monkeypatch):
    monkeypatch.setattr("app.modules.leave.router.business_today", lambda: WEEK - timedelta(days=30))
    before, start = WEEK - timedelta(days=7), WEEK - timedelta(days=1)  # Friday to Monday
    r = take(env, MAYA, start, MON)
    for week in (before, WEEK):
        sheet = env.client.get(
            "/api/timesheets/me", params={"week_start": week.isoformat()}, headers=env.h(MAYA)).json()
        assert submit(env, sheet, acknowledge_under_cap=True).status_code == 200
    resp = correct(env, r, "remove_days", days=[start.isoformat()])
    assert resp.json()["returned_weeks"] == [before.isoformat()]
    assert sheet_of(env)["status"] == "submitted"
    assert correct(env, r, "cancel").json()["returned_weeks"] == [WEEK.isoformat()]


def test_us12_past_leave_in_an_open_week_only_changes_the_leave(env):
    r = take(env, MAYA, TODAY)
    assert len(sheet_of(env)["time_off"]) == 1
    assert correct(env, r, "cancel").json()["returned_weeks"] == []
    sheet = sheet_of(env)
    assert (sheet["status"], sheet["return_reason"], sheet["time_off"]) == ("draft", "", [])


def test_us12_future_leave_is_told_to_use_the_normal_cancellation(env):
    r = take(env, MAYA, WED)
    sheet_of(env)  # open
    for body in ({"action": "cancel"}, {"action": "remove_days", "days": [WED.isoformat()]}):
        refused(correct(env, r, **body), 409, "the approver has to decide")
    assert status_of(env, r) == "approved"
    cancel(env, r, MAYA)
    refused(correct(env, r, "cancel"), 409, "one must be assigned first")  # also right when it is already waiting


def test_us12_hr_can_settle_a_cancellation_that_came_too_late(env):
    r = take(env, MAYA, WED)
    cancel(env, r, MAYA)
    submitted(env)
    assert decide(env, r, True).status_code == 409
    assert correct(env, r, "cancel").status_code == 200
    assert env.waiting(SARAH) == []
    (mine,) = env.mine(MAYA)
    assert (mine["status"], mine["cancellation"]["approved"]) == ("cancelled", True)


def test_us12_only_other_hr_staff_may_correct(env):
    r, own = take(env, MAYA, TODAY), take(env, NADIA, TODAY, approver=ELENA)
    for who in (MAYA, SARAH, ALEX, ELENA):
        assert correct(env, r, "cancel", who).status_code == 403
        assert env.client.get(URL, headers=env.h(who)).status_code == 403
    assert correct(env, own, "cancel").status_code == 403
    assert status_of(env, own) == "approved"
    assert correct(env, own, "cancel", AMARA).status_code == 200  # HR staff, not only the manager
    assert correct(env, {"id": "nope"}, "cancel").status_code == 404
    pending = env.request(MAYA, "annual", TUE)
    refused(correct(env, pending, "cancel"), 409, "This request is pending")


@pytest.mark.parametrize("body", [
    {"action": "cancel", "reason": "  "}, {"action": "remove_days"}, {"action": "cancel", "days": [WED.isoformat()]},
    {"action": "delete"},
])
def test_us12_incomplete_corrections_are_refused(env, body):
    assert correct(env, take(env, MAYA, TODAY), **body).status_code == 422


@pytest.mark.parametrize("target", ["_send_back", "audit"])
def test_us12_a_failure_halfway_changes_nothing(env, monkeypatch, target):
    r = take(env, MAYA, WED)
    submitted(env)

    def fail(*a, **k):
        raise ZeroDivisionError

    if target == "audit":  # after the sheet was changed
        monkeypatch.setattr(timesheets.timesheet_service, "_audit", fail)
    else:  # after the leave was changed
        monkeypatch.setattr(timesheets, "_send_back", fail)
    with pytest.raises(ZeroDivisionError):
        correct(env, r, "cancel")
    monkeypatch.undo()
    env.db.rollback()
    assert status_of(env, r) == "approved" and env.db.query(Timesheet).one().status == "submitted"
    assert {s.decision for s in env.db.query(GroupApproval)} == {"pending"}
    assert env.db.query(SecurityAuditLog).filter_by(event_type="leave.corrected").count() == 0
    assert env.notes(MAYA, "timesheets.leave_corrected") == []


def test_us12_a_week_submitted_after_the_sheets_were_locked_is_not_missed(env, monkeypatch):
    r = take(env, MAYA, TODAY)
    submitted(env)
    monkeypatch.setattr(timesheet_repo, "lock_weeks", lambda *a, **k: [])  # the sheet did not exist yet
    refused(correct(env, r, "cancel"), 409, "try again")
    assert status_of(env, r) == "approved"


# ---------- Leave approved after the sheet was submitted ----------


def test_us12_hr_list_shows_leave_missing_from_a_sheet_even_if_the_event_was_lost(env, monkeypatch):
    r = env.request(MAYA, "annual", WED, THU)
    own = env.request(NADIA, "annual", WED)
    take(env, DANIEL, WED)
    for who in (MAYA, NADIA, DANIEL):
        submitted(env, who)
    assert needed(env) == []
    monkeypatch.setattr(event_bus, "publish", lambda e: None)
    env.approve(SARAH, r)
    env.approve(ELENA, own)
    monkeypatch.undo()
    monkeypatch.setattr("app.modules.timesheets.router.business_today", lambda: TODAY)

    item = {"leave_request_id": r["id"], "user_id": env.uid(MAYA), "user_name": "Maya Fernando",
            "weeks": [{"week_start": WEEK.isoformat(), "hours": 12}]}
    assert needed(env) == [item]  # not her own, which another HR member corrects
    assert [i["user_name"] for i in needed(env, AMARA)] == ["Maya Fernando", "Nadia Perera"]

    resp = correct(env, r, "return_sheets", reason="Leave is missing")
    assert resp.json()["returned_weeks"] == [WEEK.isoformat()]
    sheet = sheet_of(env)
    assert (sheet["status"], sheet["return_reason"]) == ("returned", "Leave is missing")
    assert [o["hours"] for o in sheet["time_off"]] == [6, 6] and needed(env) == []
    assert status_of(env, r) == "approved"
    refused(correct(env, r, "return_sheets"), 409, "nothing to return")
    submitted(env)
    refused(correct(env, r, "return_sheets"), 409, "nothing to return")
    assert needed(env) == []


def test_us12_other_weekly_hours_or_a_holiday_need_no_correction(env):
    r = take(env, MAYA, WED, THU)
    submitted(env)
    env.client.patch(f"/api/users/{env.uid(MAYA)}", headers=env.h(NADIA), json={"weekly_capacity_hours": 20})
    holiday(env, WED)
    assert needed(env) == []
    refused(correct(env, r, "return_sheets"), 409, "nothing to return")


def test_us12_cancelling_leave_the_sheet_never_had_does_not_return_it(env):
    r = env.request(MAYA, "annual", WED, THU)
    submitted(env)
    env.approve(SARAH, r)
    # What is left of the leave is still missing, so the sheet goes back; without any leave it is right as it is.
    assert correct(env, r, "remove_days", days=[WED.isoformat()]).json()["returned_weeks"] == [WEEK.isoformat()]
    assert [o["day"] for o in submitted(env)["time_off"]] == [THU.isoformat()]
    late = env.request(MAYA, "annual", FRI)
    env.approve(SARAH, late)
    assert correct(env, late, "cancel").json()["returned_weeks"] == []
    assert sheet_of(env)["status"] == "submitted"


# ---------- Privacy ----------


def test_us12_no_reason_or_type_in_audit_notifications_or_the_hr_list(env):
    evidence(env, (("commit", MON, "10:00"), {}))
    first = take(env, MAYA, WED, code="sick")
    cancel(env, first, MAYA, reason="Private: feeling better")
    decide(env, first, False, reason="Private: refused because")
    cancel(env, first, MAYA)
    decide(env, first, True)
    second = env.request(MAYA, "annual", THU)
    submitted(env)
    env.approve(SARAH, second)
    listed = env.client.get(URL, headers=env.h(NADIA)).text
    correct(env, second, "return_sheets")
    correct(env, take(env, MAYA, TODAY), "cancel")

    env.db.expire_all()
    audit = [a for a in env.db.query(SecurityAuditLog) if a.event_type.startswith(("leave.", "timesheet.returned"))]
    assert {"leave.cancellation_requested", "leave.cancellation_refused", "leave.cancelled", "leave.corrected",
            "timesheet.returned"} <= {a.event_type for a in audit}
    assert all(a.target_user_id == env.uid(MAYA) for a in audit)
    everything = " ".join([n.message for n in env.db.query(Notification)] + [listed]
                          + [f"{a.detail} {a.metadata_json}" for a in audit]).lower()
    for private in ("private", "surgery", "hospital", "annual", "sick"):
        assert private not in everything


# ---------- Real row locks: PostgreSQL only ----------


def _race(first, second, delay=0.5):
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(first)
        b = pool.submit(lambda: (clock.sleep(delay), second())[1])
        return a.result(30), b.result(30)


def _slow(monkeypatch, owner, name, seconds=1.5):
    real = getattr(owner, name)
    monkeypatch.setattr(owner, name, lambda *a, **k: (r := real(*a, **k), clock.sleep(seconds))[0])


@needs_postgres
def test_us12_agreement_waits_for_a_submission_in_flight(env, monkeypatch):
    r = take(env, MAYA, WED)
    cancel(env, r, MAYA)
    sheet = sheet_of(env)
    env.h(SARAH), env.db.commit()
    _slow(monkeypatch, timesheets, "_variance_setting")  # it has read the leave and not saved it yet
    assert _race(lambda: submit(env, sheet, acknowledge_under_cap=True).status_code,
                 lambda: decide(env, r, True).status_code) == (200, 409)
    assert status_of(env, r) == "cancellation_requested"
    assert env.db.query(LeaveEntry).one().leave_request_id == r["id"]


@needs_postgres
def test_us12_submission_waits_for_an_agreement_in_flight(env, monkeypatch):
    r = take(env, MAYA, WED)
    cancel(env, r, MAYA)
    sheet = sheet_of(env)
    env.h(SARAH), env.db.commit()
    _slow(monkeypatch, leave_service, "week_guard")  # the week was still open when the guard looked
    assert _race(lambda: decide(env, r, True).status_code,
                 lambda: submit(env, sheet, acknowledge_under_cap=True).status_code) == (200, 200)
    assert status_of(env, r) == "cancelled" and env.db.query(LeaveEntry).count() == 0


@needs_postgres
def test_us12_correction_waits_for_a_submission_in_flight_and_returns_it(env, monkeypatch):
    r, sheet = take(env, MAYA, TODAY), sheet_of(env)
    env.h(NADIA), env.db.commit()
    _slow(monkeypatch, timesheets, "_variance_setting")
    submitted_, corrected = _race(lambda: submit(env, sheet, acknowledge_under_cap=True).status_code,
                                  lambda: correct(env, r, "cancel").json())
    assert (submitted_, corrected["returned_weeks"]) == (200, [WEEK.isoformat()])
    assert sheet_of(env)["status"] == "returned"


@needs_postgres
def test_us12_submission_waits_for_a_correction_in_flight(env, monkeypatch):
    r, sheet = take(env, MAYA, TODAY), sheet_of(env)
    env.h(NADIA), env.db.commit()
    _slow(monkeypatch, timesheet_repo, "list_locked")  # it saw an open week
    assert _race(lambda: correct(env, r, "cancel").json()["returned_weeks"],
                 lambda: submit(env, sheet, acknowledge_under_cap=True).status_code) == ([], 200)
    assert env.db.query(LeaveEntry).count() == 0


@needs_postgres
def test_us12_an_approver_cannot_approve_a_sheet_that_hr_is_returning(env, monkeypatch):
    r = take(env, MAYA, WED)
    submitted(env)
    (item,) = approvals(env, SARAH)
    env.h(NADIA), env.db.commit()
    _slow(monkeypatch, timesheet_repo, "list_approvals")  # both would read a pending step without the sheet lock
    url = f"/api/timesheets/approvals/{item['id']}/approve"
    assert _race(lambda: correct(env, r, "cancel").status_code,
                 lambda: env.client.post(url, headers=env.h(SARAH)).status_code) == (200, 409)
    assert sheet_of(env)["status"] == "returned"


@needs_postgres
@pytest.mark.parametrize("what", ["cancel", "decide", "correct", "remove_days"])
def test_us12_two_clicks_at_once_give_one_200_and_one_409(env, monkeypatch, what):
    r = take(env, MAYA, *((TODAY, TUE) if what in ("correct", "remove_days") else (JAN,)))
    if what == "decide":
        cancel(env, r, MAYA)
    url, who, bodies = {
        "cancel": (f"/api/leave/requests/{r['id']}/cancel", MAYA, [{}, {}]),
        "decide": (f"/api/leave/requests/{r['id']}/cancellation", SARAH,
                   [{"approve": True}, {"approve": False, "reason": "Refused"}]),
        "correct": (URL, NADIA, [{"leave_request_id": r["id"], "action": "cancel", "reason": WHY}] * 2),
        "remove_days": (URL, NADIA, [{"leave_request_id": r["id"], "action": "remove_days", "reason": WHY,
                                      "days": [TODAY.isoformat()]}] * 2),
    }[what]
    headers = env.h(who)
    env.db.commit()
    _slow(monkeypatch, leave_repo, "list_days", 1)
    assert _both(env, lambda c, n: c.post(url, headers=headers, json=bodies[n]).status_code) == [200, 409]


def test_us12_contract_never_gives_the_type_or_a_reason(env):
    r = take(env, MAYA, WED, FRI)
    period = leave_contract.get_period(env.db, r["id"])
    assert vars(period) == {"request_id": r["id"], "user_id": env.uid(MAYA), "start": WED, "end": FRI,
                            "days": frozenset({WED, THU, FRI})}
    assert leave_contract.list_approved(env.db) == [period]
    assert env.db.query(LeaveRequestDay).count() == 3
