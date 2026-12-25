"""US05 request leave, US06 decide it, US11 statuses and notifications."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.events import event_bus
from app.modules.identity.models import SecurityAuditLog
from app.modules.identity.repository import identity_repo
from app.modules.integrations.service import APP_ACTIONS
from app.modules.leave.calculation import pay_earliest, week_start
from app.modules.leave.models import LeaveAdjustment, LeaveHoliday, LeavePaidException, LeaveRequest, LeaveRequestDay
from app.modules.leave.repository import leave_repo
from app.modules.leave.service import _on_user_deactivated, leave_service
from app.modules.notifications.models import Notification
from app.modules.projects.models import ProjectAllocation, ProjectMembership
from app.modules.projects.repository import project_repo
from app.seed import seed_demo_world, seed_leave_defaults
from conftest import TEST_DATABASE_URL, _auth, _login

TODAY = date(2026, 12, 14)  # a Monday
MON, WED = date(2027, 1, 11), date(2027, 1, 13)
SECRET = "Private: surgery on my knee"
DANIEL, MAYA, DEVON = "daniel.okafor@surge.global", "maya.fernando@surge.global", "devon.silva@surge.global"
SARAH, ALEX = "tech.manager@surge.global", "alex.rivera@surge.global"
NADIA, AMARA, ELENA = "hr.manager@surge.global", "amara.sen@surge.global", "elena.vance@surge.global"


class Env:
    """The demo organisation with every date pinned to TODAY."""

    def __init__(self, client, db):
        self.client, self.db, self._headers, self._n = client, db, {}, 0

    def h(self, email):
        if email not in self._headers:
            self._headers[email] = _auth(_login(self.client, email)["access_token"])
        return self._headers[email]

    def uid(self, email):
        return identity_repo.get_user_by_email(self.db, email).id

    def body(self, code, start, end=None, **extra):
        return {"type_id": leave_repo.get_type_by_code(self.db, code).id, "start_date": start.isoformat(),
                "end_date": (end or start).isoformat(), **extra}

    def preview(self, who, code, start, end=None, **extra):
        return self.client.post("/api/leave/preview", headers=self.h(who), json=self.body(code, start, end, **extra))

    def send(self, who, code, start, end=None, **extra):
        self._n += 1
        body = {"client_request_id": f"form-{self._n:04}", "reason": SECRET, **self.body(code, start, end, **extra)}
        return self.client.post("/api/leave/requests", headers=self.h(who), json=body)

    def request(self, *args, **extra):
        resp = self.send(*args, **extra)
        assert resp.status_code == 201, resp.text
        return resp.json()

    def act(self, who, request, action, **body):
        url = f"/api/leave/requests/{request['id']}/{action}"
        return self.client.post(url, headers=self.h(who), json=body)

    def approve(self, who, request, **extra):
        return self.act(who, request, "approve", **{"unpaid_hours": request["unpaid_hours"], **extra})

    def waiting(self, who):
        resp = self.client.get("/api/leave/approvals", headers=self.h(who))
        assert resp.status_code == 200, resp.text
        return resp.json()

    def mine(self, who):
        return self.client.get("/api/leave/requests/me", headers=self.h(who)).json()

    def annual(self, who, year=2027, asker=None):
        resp = self.client.get(f"/api/leave/balances/{self.uid(who)}?year={year}", headers=self.h(asker or who))
        assert resp.status_code == 200, resp.text
        return next(b for b in resp.json()["balances"] if b["type_code"] == "annual")

    def notes(self, who, event):
        notes = self.client.get("/api/notifications", headers=self.h(who)).json()
        return [n for n in notes if n["event"] == event]

    def adjust(self, who, hours, year=2027, code="annual"):
        self.db.add(LeaveAdjustment(
            user_id=self.uid(who), type_id=leave_repo.get_type_by_code(self.db, code).id, year=year,
            hours=Decimal(hours), reason="Test balance", created_by_user_id=self.uid(NADIA)))
        self.db.commit()

    def join(self, project_code, who, planned=None, week=week_start(MON)):
        project = project_repo.get_by_code(self.db, project_code)
        ids = {"project_id": project.id, "user_id": self.uid(who)}
        if not self.db.query(ProjectMembership).filter_by(**ids).count():
            self.db.add(ProjectMembership(
                **ids, start_date=project.start_date, created_by_user_id=project.created_by_user_id))
        if planned is not None:
            self.db.add(ProjectAllocation(
                **ids, week_start=week, hours=planned, set_by_user_id=project.project_manager_id))
        self.db.commit()


@pytest.fixture()
def env(test_env, monkeypatch):
    monkeypatch.setattr("app.modules.leave.router.business_today", lambda: TODAY)
    client, sessions = test_env
    with sessions() as db:
        seed_leave_defaults(db, TODAY)
        seed_demo_world(db)
        db.query(LeaveAdjustment).delete()  # plain balances: 112h annual for a 40h week
        db.commit()
        yield Env(client, db)


def codes(figures):
    return [w["code"] for w in figures["warnings"]]


# ---------- US05: figures ----------


def test_us05_paid_hours_go_to_the_earliest_days():
    assert pay_earliest([Decimal(8), Decimal(0), Decimal(8), Decimal(8)], Decimal(12)) == [8, 0, 4, 0]
    assert pay_earliest([Decimal(8)], Decimal(-4)) == [0]
    assert {week_start(date(2026, 12, 12) + timedelta(days=n)) for n in range(7)} == {date(2026, 12, 12)}


def test_us05_preview_shows_figures_and_saves_nothing(env):
    resp = env.preview(DANIEL, "annual", date(2027, 1, 15), date(2027, 1, 18))  # Friday to Monday
    assert resp.status_code == 200, resp.text
    p = resp.json()
    assert [d["hours"] for d in p["days"]] == [8, 0, 0, 8]
    assert (p["total_hours"], p["paid_hours"], p["unpaid_hours"]) == (16, 16, 0)
    assert p["balances"] == [{"year": 2027, "before_hours": 112, "after_hours": 96}]
    assert (p["approver_name"], p["warnings"]) == ("Sarah Chen", [])
    assert [(w["week_start"], w["available_hours"], w["planned_hours"]) for w in p["weeks"]] == [
        ("2027-01-09", 32, None), ("2027-01-16", 32, None)]
    assert env.db.query(LeaveRequest).count() == 0


def test_us05_request_is_pending_and_reserves_its_hours(env):
    r = env.request(DANIEL, "annual", MON, part="morning")
    assert (r["status"], r["total_hours"], r["reason"], r["can_withdraw"]) == ("pending", 4, SECRET, True)
    assert (r["days"][0]["start_time"], r["days"][0]["end_time"]) == ("09:00:00", "13:00:00")
    assert (env.annual(DANIEL)["pending_hours"], env.annual(DANIEL)["available_hours"]) == (4, 108)
    assert [w["id"] for w in env.waiting(SARAH)] == [r["id"]]
    assert env.waiting(NADIA) == env.waiting(ELENA) == []


def test_us05_same_form_sent_twice_makes_one_request(env):
    first = env.request(DANIEL, "annual", MON, client_request_id="same-form-1")
    assert env.request(DANIEL, "annual", MON, client_request_id="same-form-1") == first
    assert len(env.notes(SARAH, "leave.requested")) == 1
    other = env.request(MAYA, "annual", MON, client_request_id="same-form-1")  # another person's id is not mixed up
    assert other["id"] != first["id"] and env.db.query(LeaveRequest).count() == 2


def test_us05_over_balance_warns_and_the_last_days_are_unpaid(env):
    env.adjust(DANIEL, -100)  # 12h left
    p = env.preview(DANIEL, "annual", MON, WED).json()
    assert codes(p) == ["over_balance"]
    r = env.request(DANIEL, "annual", MON, WED)
    assert [(d["paid_hours"], d["unpaid_hours"]) for d in r["days"]] == [(8, 0), (4, 4), (0, 8)]
    assert env.annual(DANIEL)["available_hours"] == 0
    assert env.preview(DANIEL, "annual", MON + timedelta(days=7)).json()["unpaid_hours"] == 8


def test_us05_balance_is_checked_per_year(env):
    env.adjust(DANIEL, -104, year=2026)  # 8h left in 2026
    r = env.preview(DANIEL, "annual", date(2026, 12, 30), date(2027, 1, 4)).json()  # Wed Thu Fri / Mon
    assert [(d["day"][5:], d["paid_hours"], d["unpaid_hours"]) for d in r["days"] if d["hours"]] == [
        ("12-30", 8, 0), ("12-31", 0, 8), ("01-01", 8, 0), ("01-04", 8, 0)]
    assert r["balances"] == [{"year": 2026, "before_hours": 8, "after_hours": 0},
                             {"year": 2027, "before_hours": 112, "after_hours": 96}]


def test_us05_bereavement_has_a_limit_per_request(env):
    r = env.request(MAYA, "bereavement", MON, MON + timedelta(days=3))  # 30h week: 18h limit, 24h asked
    assert (r["paid_hours"], r["unpaid_hours"]) == (18, 6)
    p = env.preview(MAYA, "bereavement", MON + timedelta(days=7)).json()  # a new event has its own limit
    assert (p["unpaid_hours"], p["balances"]) == (0, [])


@pytest.mark.parametrize("changes", [
    {"code": "sick"}, {"start": MON + timedelta(days=1)}, {"end": MON + timedelta(days=1)}, {"part": "full"},
    {"start_time": "10:30"}, {"end_time": "12:00"}, {"start_time": None},
])
def test_us05_same_form_id_with_other_details_is_refused(env, changes):
    form = {"code": "annual", "start": MON, "end": MON, "part": "custom", "start_time": "10:00", "end_time": "11:00",
            "client_request_id": "same-form-1"}
    first = env.request(DANIEL, **form)
    assert env.request(DANIEL, **form)["id"] == first["id"]
    resp = env.send(DANIEL, **{**form, **changes})
    assert (resp.status_code, resp.json()["detail"]) == (409, "This form was already sent with other details.")
    assert env.db.query(LeaveRequest).count() == 1


def test_us05_same_form_with_times_outside_the_working_day(env):
    form = {"part": "custom", "start_time": "07:00", "end_time": "11:00", "client_request_id": "same-form-1"}
    assert env.request(DANIEL, "annual", MON, **form) == env.request(DANIEL, "annual", MON, **form)


# ---------- US05: refusals ----------


@pytest.mark.parametrize("code,start,end,extra,status,text", [
    ("annual", WED, MON, {}, 422, "end date"),
    ("annual", date(2027, 1, 16), date(2027, 1, 17), {}, 422, "no working time"),
    ("annual", TODAY - timedelta(days=1), TODAY, {}, 422, "past"),
    ("sick", TODAY - timedelta(days=15), TODAY, {}, 422, "14 days"),
    ("annual", MON, MON + timedelta(days=60), {}, 422, "60"),
    ("annual", MON, WED, {"part": "morning"}, 422, "single day"),
    ("annual", MON, MON, {"part": "custom", "start_time": "11:00", "end_time": "10:00"}, 422, "later end time"),
    ("annual", MON, MON, {"part": "custom", "start_time": "10:00Z", "end_time": "11:00Z"}, 422, "time zone"),
    ("annual", date(9999, 12, 31), date(9999, 12, 31), {}, 422, "2100"),
])
def test_us05_refused_by_preview_and_by_submission(env, code, start, end, extra, status, text):
    for resp in (env.preview(DANIEL, code, start, end, **extra), env.send(DANIEL, code, start, end, **extra)):
        assert resp.status_code == status and text in resp.text
    assert env.db.query(LeaveRequest).count() == 0


def test_us05_edges_that_are_allowed(env):
    env.request(DANIEL, "sick", TODAY - timedelta(days=14))
    env.request(DANIEL, "annual", TODAY)
    env.request(DANIEL, "annual", MON, MON + timedelta(days=59))


def test_us05_holiday_is_no_working_time(env):
    env.db.add(LeaveHoliday(day=MON, name="Test holiday"))
    env.db.commit()
    assert env.preview(DANIEL, "annual", MON).status_code == 422
    assert env.preview(DANIEL, "annual", MON, WED).json()["total_hours"] == 16


def test_us05_types_the_person_may_not_use(env):
    assert "unpaid" in env.send(DEVON, "annual", MON).json()["detail"]  # a consultant
    r = env.request(DEVON, "unpaid", MON)
    assert (r["paid_hours"], r["unpaid_hours"]) == (0, 8)
    assert codes(env.preview(DEVON, "unpaid", WED).json()) == []

    old = env.request(DANIEL, "annual", MON)
    leave_repo.get_type_by_code(env.db, "annual").is_active = False
    env.db.commit()
    assert env.preview(DANIEL, "annual", WED).status_code == env.send(DANIEL, "annual", WED).status_code == 422
    assert env.approve(SARAH, old).status_code == 200  # an old request keeps working


def test_us05_overlap_counts_only_active_leave_at_the_same_time(env):
    morning = env.request(DANIEL, "annual", MON, part="morning")
    for extra in ({}, {"part": "morning"}, {"part": "custom", "start_time": "12:45", "end_time": "14:00"}):
        assert env.preview(DANIEL, "sick", MON, **extra).status_code == 409
        assert env.send(DANIEL, "sick", MON, **extra).status_code == 409
    afternoon = env.request(DANIEL, "annual", MON, part="afternoon")
    assert morning["total_hours"] + afternoon["total_hours"] == 8

    assert env.approve(SARAH, afternoon).status_code == 200
    assert env.send(DANIEL, "annual", MON, part="afternoon").status_code == 409  # approved still counts
    assert env.act(DANIEL, morning, "withdraw").status_code == 200
    env.request(DANIEL, "annual", MON, part="morning")  # withdrawn does not


def test_us05_parts_never_add_up_to_more_than_the_day(env):
    # Six pieces of a 30h intern's day, each rounded up to 0.25h steps on its own.
    times = ["09:00", "09:50", "10:40", "11:30", "13:00", "13:50", "14:40", "15:30", "16:20", "17:00"]
    total = 0
    for start, end in zip(times, times[1:]):
        resp = env.send(MAYA, "annual", MON, part="custom", start_time=start, end_time=end)
        assert resp.status_code in (201, 409), resp.text
        total += resp.json().get("total_hours", 0)
    assert total == 6


def test_us05_nobody_to_approve(env):
    resp = env.send(ELENA, "annual", MON)  # the only Leadership member
    assert resp.status_code == env.preview(ELENA, "annual", MON).status_code == 409
    assert "No one can approve" in resp.json()["detail"]


# ---------- US05 and US06: warnings ----------


def test_us05_absent_teammates_are_a_number_only(env):
    env.join("TECH-NOVA", DANIEL)  # with Maya
    r = env.request(MAYA, "sick", MON, part="morning")
    assert codes(env.preview(DANIEL, "annual", MON, WED).json()) == []  # pending leave is nobody's business
    assert env.approve(SARAH, r).status_code == 200
    resp = env.preview(DANIEL, "annual", MON, WED)
    [warning] = resp.json()["warnings"]
    assert warning == {"code": "teammates_absent", "message": "1 teammate has approved leave in this period."}
    assert "Maya" not in resp.text and SECRET not in resp.text and "Sick" not in resp.text
    assert codes(env.preview(DANIEL, "annual", WED).json()) == []
    assert codes(env.preview(DEVON, "unpaid", MON).json()) == []  # another project


def test_us05_future_sick_leave_is_a_warning(env):
    assert codes(env.preview(DANIEL, "sick", TODAY).json()) == []
    assert codes(env.preview(DANIEL, "sick", MON).json()) == ["future_sick"]
    assert env.send(DANIEL, "sick", MON).status_code == 201


def test_us06_shortfall_warns_and_tells_the_project_manager_hours_only(env):
    env.join("TECH-NOVA", DANIEL, planned=20)
    env.join("TECH-ORBIT", DANIEL, planned=8)
    assert codes(env.preview(DANIEL, "sick", MON, part="morning").json()) == ["future_sick"]  # 36h left, 28h planned
    r = env.request(DANIEL, "sick", MON, WED)  # 16h left
    [item] = env.waiting(SARAH)
    assert [(w["available_hours"], w["planned_hours"], w["short_hours"]) for w in item["weeks"]] == [(16, 28, 12)]
    assert "below_allocation" in codes(item)
    assert env.notes(ALEX, "leave.allocation_shortfall") == []
    assert env.approve(SARAH, r).status_code == 200
    [note] = env.notes(ALEX, "leave.allocation_shortfall")  # one, although he manages both projects
    assert note["message"] == (
        "Daniel Okafor has fewer hours than planned. week of 2027-01-09: 16h left, 12h short.")
    assert note["link"] == "planning"


def test_us06_no_shortfall_no_message(env):
    env.join("TECH-NOVA", DANIEL, planned=32)
    assert env.approve(SARAH, env.request(DANIEL, "annual", MON)).status_code == 200  # exactly 32h left
    assert env.notes(ALEX, "leave.allocation_shortfall") == []


# ---------- US06: decisions ----------


def test_us06_approve_uses_the_balance_and_a_second_decision_is_refused(env):
    r = env.request(DANIEL, "annual", MON, WED)
    [item] = env.waiting(SARAH)
    assert (item["stage"], item["reason"], item["type_name"]) == ("approval", SECRET, "Annual leave")
    assert item["balances"] == [{"year": 2027, "before_hours": 112, "after_hours": 88}]  # own hours not counted twice
    assert env.approve(SARAH, r).json() == {"id": r["id"], "status": "approved"}
    balance = env.annual(DANIEL)
    assert (balance["used_hours"], balance["pending_hours"], balance["available_hours"]) == (24, 0, 88)
    assert env.approve(SARAH, r).status_code == 409
    assert env.act(SARAH, r, "reject", reason="Too late").status_code == 409
    assert env.act(DANIEL, r, "withdraw").status_code == 409
    assert env.waiting(SARAH) == [] and env.annual(DANIEL) == balance


def test_us06_reject_needs_a_reason_and_releases_the_hours(env):
    r = env.request(DANIEL, "annual", MON)
    for bad in ({}, {"reason": "   "}):
        assert env.act(SARAH, r, "reject", **bad).status_code == 422
    assert env.act(SARAH, r, "reject", reason="Release week").status_code == 200
    [mine] = env.mine(DANIEL)
    assert (mine["status"], mine["decision_reason"], mine["can_withdraw"]) == ("rejected", "Release week", False)
    assert env.annual(DANIEL)["available_hours"] == 112


def test_us06_only_the_assigned_approver_decides(env):
    r = env.request(DANIEL, "annual", MON)
    for who in (DANIEL, MAYA, ALEX, NADIA, ELENA):
        assert env.approve(who, r).status_code == 403
        assert env.act(who, r, "reject", reason="No thanks").status_code == 403
    assert env.act(MAYA, r, "withdraw").status_code == 403
    assert env.approve(SARAH, {"id": "none", "unpaid_hours": 0}).status_code == 404
    assert env.mine(DANIEL)[0]["status"] == "pending"
    env.db.expire_all()
    assert env.db.query(SecurityAuditLog).filter_by(event_type="rbac.denied").count() == 11


def test_us06_leadership_decides_for_managers_and_reads_their_balance(env):
    r = env.request(SARAH, "annual", MON)
    assert [w["id"] for w in env.waiting(ELENA)] == [r["id"]]
    assert env.annual(SARAH, asker=ELENA)["pending_hours"] == 8
    assert env.client.get(f"/api/leave/balances/{env.uid(DANIEL)}", headers=env.h(ELENA)).status_code == 403
    assert env.approve(SARAH, r).status_code == 403
    assert env.approve(ELENA, r).status_code == 200


def test_us06_worse_split_than_the_approver_saw_is_refused_with_new_figures(env):
    r = env.request(DANIEL, "annual", MON, WED)
    env.adjust(DANIEL, -100)  # 12h left for 24h of leave
    resp = env.approve(SARAH, r)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "12h" in detail["message"]
    assert (detail["total_hours"], detail["paid_hours"], detail["unpaid_hours"]) == (24, 12, 12)
    assert env.mine(DANIEL)[0]["status"] == "pending"
    [item] = env.waiting(SARAH)  # the list shows the same figures
    assert item["unpaid_hours"] == 12
    assert env.approve(SARAH, item).status_code == 200
    [mine] = env.mine(DANIEL)
    assert [(d["paid_hours"], d["unpaid_hours"]) for d in mine["days"]] == [(8, 0), (4, 4), (0, 8)]
    assert env.annual(DANIEL)["available_hours"] == 0


def test_us06_better_split_is_used(env):
    env.adjust(DANIEL, -100)
    r = env.request(DANIEL, "annual", MON, WED)
    env.adjust(DANIEL, 100)
    assert env.approve(SARAH, r).status_code == 200
    assert env.mine(DANIEL)[0]["unpaid_hours"] == 0


def _two_requests_then_8h_left(env):
    a = env.request(DANIEL, "annual", MON, MON + timedelta(days=1))
    b = env.request(DANIEL, "annual", WED)
    env.adjust(DANIEL, -104)
    return a, b


def _paid(env):
    return {r["id"]: r["paid_hours"] for r in env.mine(DANIEL)}


def test_us06_older_request_keeps_its_claim_when_approved_first(env):
    a, b = _two_requests_then_8h_left(env)
    assert [(w["id"], w["paid_hours"], w["balances"][0]["before_hours"]) for w in env.waiting(SARAH)] == [
        (a["id"], 8, 8), (b["id"], 0, 0)]
    resp = env.approve(SARAH, a)
    assert (resp.status_code, resp.json()["detail"]["unpaid_hours"]) == (409, 8)
    assert env.approve(SARAH, a, unpaid_hours=8).status_code == 200
    assert env.approve(SARAH, b, unpaid_hours=8).status_code == 200
    assert _paid(env) == {a["id"]: 8, b["id"]: 0}
    assert env.annual(DANIEL)["available_hours"] == 0


def test_us06_older_request_keeps_its_claim_when_approved_last(env):
    a, b = _two_requests_then_8h_left(env)
    assert env.approve(SARAH, b, unpaid_hours=8).status_code == 200
    assert env.approve(SARAH, a, unpaid_hours=8).status_code == 200
    assert _paid(env) == {a["id"]: 8, b["id"]: 0}
    assert env.annual(DANIEL)["available_hours"] == 0


def test_us06_newer_request_approved_first_never_overdraws(env):
    env.adjust(DANIEL, -104)
    a = env.request(DANIEL, "annual", MON, MON + timedelta(days=1))  # 8h paid, 8h unpaid
    env.adjust(DANIEL, 8)
    b = env.request(DANIEL, "annual", WED)  # the 8 new hours
    assert env.approve(SARAH, b).status_code == 200
    assert env.approve(SARAH, a).status_code == 200  # no worse than it was
    assert _paid(env) == {a["id"]: 8, b["id"]: 8}
    assert env.annual(DANIEL)["available_hours"] == 0


def test_us06_requests_of_the_same_moment_are_ordered_by_id(env):
    a, b = _two_requests_then_8h_left(env)
    env.db.query(LeaveRequest).update({"created_at": datetime(2026, 12, 14, tzinfo=timezone.utc)})
    env.db.commit()
    first = min(a["id"], b["id"])
    assert {w["id"]: w["balances"][0]["before_hours"] for w in env.waiting(SARAH)}[first] == 8
    assert sorted(w["balances"][0]["before_hours"] for w in env.waiting(SARAH)) == [0, 8]


# ---------- US06: paid leave above the balance ----------


def _over_balance(env, who=DANIEL, approver=SARAH):
    env.adjust(who, -100)
    r = env.request(who, "annual", MON, WED)  # 12h paid, 12h above
    assert env.waiting(approver)[0]["can_keep_paid"] is True
    resp = env.approve(approver, r, keep_paid=True, paid_reason="Funeral abroad")
    assert resp.json()["status"] == "awaiting_signoff", resp.text
    return r


def test_us06_sign_off_keeps_the_hours_paid_outside_the_balance(env):
    r = _over_balance(env)
    assert env.waiting(SARAH) == []
    for who in (NADIA, ELENA):
        [item] = env.waiting(who)
        assert (item["stage"], item["paid_reason"], item["unpaid_hours"]) == ("signoff", "Funeral abroad", 12)
        assert item["reason"] is None and SECRET not in str(item)
        assert item["balances"] == [{"year": 2027, "before_hours": 12, "after_hours": 0}]
        assert len(env.notes(who, "leave.signoff_requested")) == 1
    assert env.annual(DANIEL)["pending_hours"] == 12

    body = {"approve": True, "reason": "Agreed", "unpaid_hours": 12}
    for who in (SARAH, DANIEL, AMARA, MAYA):  # the approver, the employee, HR staff and a teammate
        assert env.act(who, r, "signoff", **body).status_code == 403
    assert env.act(NADIA, r, "signoff", **{**body, "reason": " "}).status_code == 422
    assert env.act(NADIA, r, "signoff", **body).json()["status"] == "approved"
    assert env.act(ELENA, r, "signoff", **body).status_code == 409

    [mine] = env.mine(DANIEL)
    assert (mine["paid_hours"], mine["unpaid_hours"]) == (24, 0)
    assert mine["paid_exception"] == {"hours": 12, "approved": True, "signoff_reason": "Agreed"}
    assert "Funeral abroad" not in str(mine)
    balance = env.annual(DANIEL)
    assert (balance["used_hours"], balance["available_hours"]) == (12, 0)
    env.db.expire_all()
    exception = env.db.query(LeavePaidException).one()
    assert exception.signed_off_by_user_id == env.uid(NADIA) and exception.signed_off_at


def test_us06_refused_sign_off_approves_with_unpaid_hours(env):
    r = _over_balance(env)
    assert env.act(ELENA, r, "signoff", approve=False, reason="Budget", unpaid_hours=12).json()["status"] == "approved"
    [mine] = env.mine(DANIEL)
    assert (mine["paid_hours"], mine["unpaid_hours"], mine["paid_exception"]["approved"]) == (12, 12, False)


def test_us06_sign_off_also_refuses_figures_that_became_worse(env):
    r = _over_balance(env)
    env.adjust(DANIEL, -4)
    resp = env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12)
    assert (resp.status_code, resp.json()["detail"]["unpaid_hours"]) == (409, 16)
    assert env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=16).status_code == 200
    assert env.mine(DANIEL)[0]["paid_exception"]["hours"] == 16


def test_us06_waiting_for_sign_off_can_still_be_withdrawn_but_not_decided_again(env):
    r = _over_balance(env)
    assert env.approve(SARAH, r, unpaid_hours=12).status_code == 409
    assert env.act(DANIEL, r, "withdraw").json()["status"] == "withdrawn"
    assert env.annual(DANIEL)["available_hours"] == 12
    assert env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12).status_code == 409


def test_us06_nobody_to_sign_off_means_the_hours_stay_unpaid(env):
    env.adjust(NADIA, -108)
    r = env.request(NADIA, "annual", MON)  # approved by the only Leadership member
    assert env.waiting(ELENA)[0]["can_keep_paid"] is False
    assert env.approve(ELENA, r, keep_paid=True, paid_reason="Long service").status_code == 409
    assert env.mine(NADIA)[0]["status"] == "pending"
    assert env.approve(ELENA, r).status_code == 200

    env.adjust(AMARA, -108)
    env.request(AMARA, "annual", MON)  # her approver is the HR manager, so only Leadership can sign
    [item] = env.waiting(NADIA)
    assert env.approve(NADIA, item, keep_paid=True, paid_reason="Long service").status_code == 200
    assert env.waiting(NADIA) == [] and len(env.waiting(ELENA)) == 1


def test_us06_keep_paid_needs_a_reason_and_hours_above_the_balance(env):
    r = env.request(DANIEL, "annual", MON)
    assert env.approve(SARAH, r, keep_paid=True).status_code == 422
    assert env.approve(SARAH, r, keep_paid=True, paid_reason="Just in case").status_code == 422
    unpaid = env.request(DANIEL, "unpaid", WED)
    assert env.approve(SARAH, unpaid, keep_paid=True, paid_reason="Just in case").status_code == 422
    assert [w["can_keep_paid"] for w in env.waiting(SARAH)] == [False, False]


def _set_role(env, who, role, manager=None):
    user = identity_repo.get_user_by_email(env.db, who)
    user.role, user.manager_id = role, manager and env.uid(manager)
    env.db.commit()


def test_us06_sign_off_nobody_can_give_goes_back_to_the_approver(env):
    r = _over_balance(env)
    _set_role(env, NADIA, "employee", manager=ELENA)
    assert len(env.waiting(ELENA)) == 1 and env.waiting(NADIA) == []  # one person left who can sign
    assert env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12).status_code == 403
    assert env.mine(DANIEL)[0]["status"] == "awaiting_signoff"

    _set_role(env, ELENA, "employee")
    [item] = env.waiting(SARAH)
    assert (item["id"], item["stage"], item["unpaid_hours"], item["can_keep_paid"]) == (r["id"], "approval", 12, False)
    [note] = env.notes(SARAH, "leave.signoff_cancelled")
    assert note["link"] == "approvals" and "decide it again" in note["message"]
    env.waiting(SARAH)
    assert len(env.notes(SARAH, "leave.signoff_cancelled")) == 1
    env.db.expire_all()
    assert env.db.query(LeavePaidException).count() == 0
    assert env.db.query(SecurityAuditLog).filter_by(event_type="leave.signoff_cancelled").count() == 1

    _set_role(env, NADIA, "manager")  # a second round notifies again
    assert env.approve(SARAH, item, keep_paid=True, paid_reason="Funeral abroad").json()["status"] == "awaiting_signoff"
    assert len(env.notes(NADIA, "leave.signoff_requested")) == 2
    _set_role(env, NADIA, "employee")
    [item] = env.waiting(SARAH)
    assert env.approve(SARAH, item).json()["status"] == "approved"
    assert env.mine(DANIEL)[0]["unpaid_hours"] == 12


# ---------- US11: statuses, notifications, privacy ----------


def test_us11_notifications_and_audit_never_carry_a_reason_or_the_type(env):
    env.join("TECH-NOVA", DANIEL, planned=40)
    signed = _over_balance(env)
    env.act(NADIA, signed, "signoff", approve=True, reason="Signed because", unpaid_hours=12)
    rejected = env.request(DANIEL, "sick", date(2027, 2, 1))
    env.act(SARAH, rejected, "reject", reason="Rejected because")
    withdrawn = env.request(DANIEL, "bereavement", date(2027, 2, 2))
    env.act(DANIEL, withdrawn, "withdraw")

    env.db.expire_all()
    notes = env.db.query(Notification).filter(Notification.event.like("leave.%")).all()
    audit = env.db.query(SecurityAuditLog).filter(SecurityAuditLog.event_type.like("leave.%")).all()
    assert {n.event for n in notes} == {
        "leave.requested", "leave.signoff_requested", "leave.approved", "leave.rejected", "leave.allocation_shortfall"}
    assert {a.event_type for a in audit} == {
        "leave.requested", "leave.signoff_requested", "leave.paid_exception_approved", "leave.approved",
        "leave.rejected", "leave.withdrawn"}
    everything = " ".join([n.message for n in notes] + [f"{a.detail} {a.metadata_json}" for a in audit]).lower()
    for private in (SECRET, "funeral", "because", "annual", "sick", "bereavement"):
        assert private.lower() not in everything
    assert all(a.target_user_id == env.uid(DANIEL) for a in audit)
    assert not any(name.startswith("leave.") for name in APP_ACTIONS)

    assert {n["link"] for n in env.notes(DANIEL, "leave.approved") + env.notes(DANIEL, "leave.rejected")} == {"leave"}
    assert {n["link"] for n in env.notes(SARAH, "leave.requested")} == {"approvals"}
    assert [r["status"] for r in env.mine(DANIEL)] == ["withdrawn", "rejected", "approved"]


def test_us11_hr_sees_status_and_hours_only(env):
    env.request(DANIEL, "sick", MON)
    resp = env.client.get("/api/leave/requests", headers=env.h(AMARA))
    [row] = resp.json()
    assert (row["user_name"], row["status"], row["total_hours"], row["approver_name"], row["approver_active"]) == (
        "Daniel Okafor", "pending", 8, "Sarah Chen", True)
    assert not {"reason", "type_id", "type_name"} & row.keys() and SECRET not in resp.text and "Sick" not in resp.text
    assert env.client.get("/api/leave/requests?status=approved", headers=env.h(AMARA)).json() == []
    for who in (DANIEL, SARAH, ELENA):
        assert env.client.get("/api/leave/requests", headers=env.h(who)).status_code == 403
    assert env.mine(MAYA) == []


def _deactivate(env, email):
    resp = env.client.post("/api/account-requests/lifecycle", headers=env.h(NADIA), json={
        "target_user_id": env.uid(email), "request_type": "deactivation", "reason": "Left the company"})
    assert resp.status_code in (200, 201), resp.text
    resp = env.client.post(f"/api/account-requests/{resp.json()['id']}/review", headers=env.h("it.manager@surge.global"),
                           json={"decision": "approve", "review_note": "Verified"})
    assert resp.status_code == 200, resp.text


def test_us06_requests_of_a_manager_who_left_move_to_leadership(env):
    r = env.request(DANIEL, "annual", MON)
    _deactivate(env, SARAH)
    assert [w["id"] for w in env.waiting(ELENA)] == [r["id"]]
    assert len(env.notes(ELENA, "leave.requested")) == 1
    assert env.approve(ELENA, r).status_code == 200


def _replace_sarah(env):
    """HR makes Sarah an employee; Alex becomes the department manager."""
    _set_role(env, SARAH, "employee", manager=ALEX)
    _set_role(env, ALEX, "manager")
    for who in (DANIEL, MAYA):
        identity_repo.get_user_by_email(env.db, who).manager_id = env.uid(ALEX)
    env.db.commit()


def test_us06_replaced_manager_can_neither_decide_nor_see_the_request(env):
    r = env.request(DANIEL, "annual", MON)
    other = env.request(MAYA, "annual", MON)
    _replace_sarah(env)
    assert env.mine(DANIEL)[0]["approver_name"] == "Alex Rivera"
    assert env.approve(SARAH, r).status_code == 403  # nothing has moved the request yet
    assert env.act(SARAH, r, "reject", reason="Not yours").status_code == 403
    assert env.approve(ALEX, r).status_code == 200
    env.db.expire_all()
    assert env.db.get(LeaveRequest, r["id"]).approver_id == env.uid(ALEX)

    assert env.waiting(SARAH) == []
    assert [w["id"] for w in env.waiting(ALEX)] == [other["id"]]
    assert len(env.notes(ALEX, "leave.requested")) == 1


def test_us06_demoted_approver_is_out_even_with_nobody_to_take_over(env):
    r = env.request(SARAH, "annual", MON)
    elena = identity_repo.get_user_by_email(env.db, ELENA)  # only Leadership members may be in that department
    elena.department_id = identity_repo.get_user_by_email(env.db, "kevin.rodrigo@surge.global").department_id
    _set_role(env, ELENA, "employee", manager="it.manager@surge.global")
    assert env.waiting(ELENA) == []
    assert env.approve(ELENA, r).status_code == 403
    [row] = env.client.get("/api/leave/requests", headers=env.h(NADIA)).json()
    assert (row["status"], row["approver_active"]) == ("pending", False)


def test_us06_a_second_leadership_member_does_not_take_over(env):
    r = env.request(SARAH, "annual", MON)
    kevin = identity_repo.get_user_by_email(env.db, "kevin.rodrigo@surge.global")
    kevin.department_id = identity_repo.get_user_by_email(env.db, ELENA).department_id
    kevin.role, kevin.manager_id, kevin.full_name = "leadership", None, "Aaron First"
    env.db.commit()
    assert env.waiting(kevin.email) == []
    assert [w["id"] for w in env.waiting(ELENA)] == [r["id"]]


def test_us06_manager_change_during_sign_off_keeps_who_may_sign(env):
    r = _over_balance(env)
    _replace_sarah(env)
    assert env.waiting(SARAH) == env.waiting(ALEX) == []
    assert env.act(SARAH, r, "signoff", approve=True, reason="Mine", unpaid_hours=12).status_code == 403
    assert env.act(ALEX, r, "signoff", approve=True, reason="Mine", unpaid_hours=12).status_code == 403
    assert env.act(NADIA, r, "signoff", approve=True, reason="Agreed", unpaid_hours=12).status_code == 200


def test_us06_request_with_no_approver_left_stays_visible_to_hr(env):
    r = env.request(SARAH, "annual", MON)
    elena = identity_repo.get_user_by_email(env.db, ELENA)
    elena.is_active = False
    env.db.commit()
    leave_service.move_waiting_requests(env.db)
    [row] = env.client.get("/api/leave/requests?status=pending", headers=env.h(NADIA)).json()
    assert (row["id"], row["approver_active"]) == (r["id"], False)

    kevin = identity_repo.get_user_by_email(env.db, "kevin.rodrigo@surge.global")  # a new Leadership member
    kevin.department_id, kevin.role, kevin.manager_id = elena.department_id, "leadership", None
    env.db.commit()
    assert [w["id"] for w in env.waiting("kevin.rodrigo@surge.global")] == [r["id"]]  # opening Approvals is enough


def test_us06_deactivation_subscriber_is_registered_once():
    handlers = event_bus._handlers["identity.user_deactivated"]
    assert handlers.count(_on_user_deactivated) == 1


# ---------- Real row locks: PostgreSQL only ----------

needs_postgres = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to a PostgreSQL database")


def _both(env, call):
    # A second client so each request has its own event loop; entering it would run the lifespan again.
    with ThreadPoolExecutor(2) as pool:
        return sorted(pool.map(call, [env.client, TestClient(env.client.app)], [0, 1], timeout=30))


@needs_postgres
def test_us06_two_simultaneous_approvals_give_one_200_and_one_409(env, monkeypatch):
    r = env.request(DANIEL, "annual", MON)
    headers = env.h(SARAH)
    env.db.commit()
    # Hold each request between checking the status and deciding, so that without the lock both see "pending".
    list_days = leave_repo.list_days
    monkeypatch.setattr(leave_repo, "list_days", lambda *a, **k: (time.sleep(1), list_days(*a, **k))[1])
    url = f"/api/leave/requests/{r['id']}/approve"
    assert _both(env, lambda c, _: c.post(url, headers=headers, json={"unpaid_hours": 0}).status_code) == [200, 409]
    assert env.db.query(SecurityAuditLog).filter_by(event_type="leave.approved").count() == 1


@needs_postgres
@pytest.mark.parametrize("ids,expected", [(("same-form", "same-form"), [201, 201]), (("form-one", "form-two"), [201, 409])])
def test_us05_two_simultaneous_submissions_make_one_request(env, monkeypatch, ids, expected):
    headers, body = env.h(DANIEL), env.body("annual", MON)
    leave_repo.lock_account(env.db, env.uid(DANIEL))  # the row exists, or inserting it would do the locking
    env.db.commit()
    get_type = leave_repo.get_type
    monkeypatch.setattr(leave_repo, "get_type", lambda *a, **k: (time.sleep(1), get_type(*a, **k))[1])
    send = lambda c, n: c.post(
        "/api/leave/requests", headers=headers, json={**body, "client_request_id": ids[n]}).status_code
    assert _both(env, send) == expected
    assert env.db.query(LeaveRequest).count() == env.db.query(LeaveRequestDay).count() == 1


@needs_postgres
def test_us06_sign_off_and_moving_back_do_not_race(env, monkeypatch):
    r = _over_balance(env)
    headers, sessions = env.h(NADIA), type(env.db)
    env.db.commit()
    # The sign-off holds the lock while the other side already believes that nobody can sign.
    get_exception = leave_repo.get_exception
    monkeypatch.setattr(leave_repo, "get_exception", lambda *a, **k: (time.sleep(1), get_exception(*a, **k))[1])
    must_move, seen = leave_service._must_move, []

    def nobody_can_sign(db, request):
        seen.append(request.status)
        return request.status == "awaiting_signoff" or must_move(db, request)

    monkeypatch.setattr(leave_service, "_must_move", nobody_can_sign)

    def move():
        time.sleep(0.3)
        with sessions(bind=env.db.get_bind()) as db:
            leave_service.move_waiting_requests(db)

    with ThreadPoolExecutor(2) as pool:
        moving = pool.submit(move)
        signed = pool.submit(lambda: env.client.post(
            f"/api/leave/requests/{r['id']}/signoff", headers=headers,
            json={"approve": True, "reason": "Agreed", "unpaid_hours": 12}).status_code)
        assert signed.result(30) == 200
        moving.result(30)
    assert seen == ["awaiting_signoff", "approved"]  # re-checked under the lock
    assert env.db.query(LeavePaidException).one().approved is True
    assert env.mine(DANIEL)[0]["status"] == "approved"
