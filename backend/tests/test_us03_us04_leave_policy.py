"""US03 leave types, policies and holidays; US04 balances; and the leave hour calculation."""

from datetime import date, time
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.working_time import day_limit
from app.modules.identity.models import SecurityAuditLog
from app.modules.identity.repository import identity_repo
from app.modules.identity.service import RequestContext
from app.modules.leave.calculation import calculate_leave, policy_hours_for_year
from app.modules.leave.contracts import leave_contract
from app.modules.leave.models import (
    LeaveAccount,
    LeaveAdjustment,
    LeaveHoliday,
    LeavePart,
    LeavePolicy,
    LeaveRequest,
    LeaveRequestDay,
    LeaveType,
)
from app.modules.leave.repository import leave_repo
from app.modules.leave.schemas import HolidayCreateRequest, LeavePolicyCreateRequest
from app.modules.leave.service import leave_service
from app.seed import seed_demo_world, seed_leave_defaults
from conftest import _auth, _login

TODAY = date(2026, 12, 14)  # a Monday; also the year the default policies start
CTX = RequestContext(ip_address="", user_agent="")
DANIEL, MAYA, DEVON = "daniel.okafor@surge.global", "maya.fernando@surge.global", "devon.silva@surge.global"
HR, TECH_MANAGER = "hr.manager@surge.global", "tech.manager@surge.global"


@pytest.fixture()
def leave_env(test_env):
    client, sessions = test_env
    with sessions() as db:
        seed_leave_defaults(db, TODAY)
        yield client, db


def _headers(client, email):
    return _auth(_login(client, email)["access_token"])


def _user_id(db, email):
    return identity_repo.get_user_by_email(db, email).id


def _type_id(db, code):
    return leave_repo.get_type_by_code(db, code).id


def _balance(client, headers, *, code="annual", year=2026, who="me"):
    resp = client.get(f"/api/leave/balances/{who}?year={year}", headers=headers)
    assert resp.status_code == 200, resp.text
    return {b["type_code"]: b for b in resp.json()["balances"]}[code]


def _add_request(db, email, status, days, *, code="annual"):
    """days: (day, paid hours, unpaid hours)"""
    request = LeaveRequest(
        user_id=_user_id(db, email), type_id=_type_id(db, code), status=status,
        approver_id=_user_id(db, TECH_MANAGER), client_request_id=f"{status}-{days[0][0]}",
    )
    db.add(request)
    db.flush()
    for day, paid, unpaid in days:
        db.add(LeaveRequestDay(request_id=request.id, day=day, paid_hours=paid, unpaid_hours=unpaid))
    db.commit()


# ---------- Hour calculation ----------


@pytest.mark.parametrize("weekly,hours", [(40, "8"), (30, "6"), (20, "4"), (37, "7.25"), (37.5, "7.5")])
def test_us03_full_day_is_the_persons_daily_limit(weekly, hours):
    assert day_limit(weekly, TODAY) == Decimal(hours)
    [day] = calculate_leave(weekly, TODAY, TODAY, set())
    assert (day.hours, day.start, day.end) == (Decimal(hours), time(9), time(17))


def test_us03_week_counts_neither_holiday_nor_weekend():
    days = calculate_leave(40, date(2026, 12, 19), date(2026, 12, 25), {date(2026, 12, 25)})  # Sat to Fri
    assert [d.hours for d in days] == [0, 0, 8, 8, 8, 8, 0]
    assert days[0].start is None and days[-1].start is None


@pytest.mark.parametrize("weekly,morning,afternoon", [(40, "4", "4"), (30, "3", "3"), (37, "3.75", "3.5")])
def test_us03_halves_are_quarters_and_add_up_to_the_day(weekly, morning, afternoon):
    [am] = calculate_leave(weekly, TODAY, TODAY, set(), LeavePart.MORNING)
    [pm] = calculate_leave(weekly, TODAY, TODAY, set(), LeavePart.AFTERNOON)
    assert (am.hours, am.start, am.end) == (Decimal(morning), time(9), time(13))
    assert (pm.hours, pm.start, pm.end) == (Decimal(afternoon), time(13), time(17))
    assert am.hours + pm.hours == day_limit(weekly, TODAY)


@pytest.mark.parametrize("weekly,start,end,hours", [
    (40, time(14), time(16), "2"),
    (40, time(11), time(14), "2.5"),  # lunch is not counted
    (40, time(12), time(12, 30), "0"),  # only lunch
    (40, time(7), time(10), "1"),  # before 09:00 is not counted
    (40, time(18), time(20), "0"),
    (40, time(9), time(10, 10), "1.25"),
    (20, time(9), time(17), "4"),  # up to the day's limit
])
def test_us03_custom_period(weekly, start, end, hours):
    [day] = calculate_leave(weekly, TODAY, TODAY, set(), LeavePart.CUSTOM, start, end)
    assert day.hours == Decimal(hours)
    if day.hours:
        assert (day.start, day.end) == (max(start, time(9)), min(end, time(17)))
    else:
        assert day.start is None and day.end is None


@pytest.mark.parametrize("args", [
    (TODAY, date(2026, 12, 13), set()),
    (TODAY, date(2026, 12, 15), set(), LeavePart.MORNING),
    (TODAY, TODAY, set(), LeavePart.CUSTOM),
    (TODAY, TODAY, set(), LeavePart.CUSTOM, time(14), time(14)),
])
def test_us03_impossible_periods_are_refused(args):
    with pytest.raises(ValueError):
        calculate_leave(40, *args)


def test_us03_policy_for_a_year():
    policies = [(date(2027, 7, 1), Decimal(160)), (date(2026, 3, 1), Decimal(112))]
    assert policy_hours_for_year(policies, 2025) == 0
    assert policy_hours_for_year(policies, 2026) == 112  # none on 1 January: the first of the year
    assert policy_hours_for_year(policies, 2027) == 112  # a mid-year change waits
    assert policy_hours_for_year(policies, 2028) == 160
    assert policy_hours_for_year([(date(2027, 1, 1), Decimal(120)), *policies], 2027) == 120


# ---------- Defaults ----------


def test_us03_defaults_are_added_once_and_never_undo_hr_changes(leave_env):
    _, db = leave_env
    db.scalar(select(LeaveType).where(LeaveType.code == "sick")).is_active = False
    db.commit()
    seed_leave_defaults(db, date(2027, 1, 5))
    types = {t.code: t for t in leave_repo.list_types(db)}
    assert set(types) == {"annual", "sick", "bereavement", "unpaid"}
    assert types["sick"].is_active is False
    assert [p.effective_from for p in leave_repo.list_policies(db)] == [date(2026, 1, 1)] * 2


def test_us03_demo_world_seeds_holidays_and_adjustments_once(leave_env):
    _, db = leave_env
    seed_demo_world(db)
    counts = [db.scalar(select(func.count()).select_from(m)) for m in (LeaveHoliday, LeaveAdjustment)]
    seed_demo_world(db)
    assert [db.scalar(select(func.count()).select_from(m)) for m in (LeaveHoliday, LeaveAdjustment)] == counts
    assert leave_contract.list_holidays(db, start=date(2026, 12, 25), end=date(2027, 2, 4)) == {
        date(2026, 12, 25): "Christmas Day", date(2027, 2, 4): "Independence Day",
    }


# ---------- HR settings ----------


def test_us03_only_hr_changes_settings_and_a_refusal_is_audited(leave_env):
    client, db = leave_env
    type_id = _type_id(db, "annual")
    calls = [
        ("post", "/api/leave/types", {"code": "study", "name": "Study leave", "balance_limited": False}),
        ("patch", f"/api/leave/types/{type_id}", {"is_active": False}),
        ("get", "/api/leave/policies", None),
        ("post", "/api/leave/policies", {"type_id": type_id, "hours_per_year": 1, "effective_from": "2099-01-01"}),
        ("post", "/api/leave/holidays", {"day": "2099-12-25", "name": "Christmas Day"}),
        ("delete", "/api/leave/holidays/any", None),
        ("get", "/api/leave/adjustments", None),
        ("post", "/api/leave/adjustments",
         {"user_id": _user_id(db, DANIEL), "type_id": type_id, "year": 2026, "hours": 8, "reason": "Extra day"}),
    ]
    for email in (DANIEL, TECH_MANAGER):
        headers = _headers(client, email)
        for method, path, body in calls:
            resp = client.request(method, path, headers=headers, json=body)
            assert resp.status_code == 403, (email, method, path)
        assert client.get("/api/leave/types", headers=headers).status_code == 200
        assert client.get("/api/leave/holidays", headers=headers).status_code == 200
    denied = db.scalar(select(func.count()).where(SecurityAuditLog.event_type == "rbac.denied"))
    assert denied == 2 * len(calls)
    assert client.get("/api/leave/types").status_code == 401


def test_us03_hr_adds_and_switches_off_a_type(leave_env):
    client, db = leave_env
    hr = _headers(client, HR)
    body = {"code": "study", "name": "Study leave", "balance_limited": True}
    created = client.post("/api/leave/types", headers=hr, json=body)
    assert created.status_code == 201, created.text
    assert client.post("/api/leave/types", headers=hr, json=body).status_code == 409
    assert _balance(client, hr, code="study")["entitlement_hours"] == 0  # no policy yet

    url = f"/api/leave/types/{created.json()['id']}"
    off = client.patch(url, headers=hr, json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert client.patch(url, headers=hr, json={}).status_code == 422
    assert client.patch(url, headers=hr, json={"request_limit_hours": 8}).status_code == 422
    bereavement = client.patch(
        f"/api/leave/types/{_type_id(db, 'bereavement')}", headers=hr, json={"request_limit_hours": 40}
    )
    assert bereavement.json()["request_limit_hours"] == 40
    audit = db.scalars(select(SecurityAuditLog).where(SecurityAuditLog.event_type == "leave.type_updated")).all()
    assert {"code": "bereavement", "old": {"request_limit_hours": 24}, "new": {"request_limit_hours": 40}} in [
        a.metadata_json for a in audit
    ]


@pytest.mark.parametrize("extra", [
    {"balance_limited": True, "request_limit_hours": 8},
    {"balance_limited": True, "is_paid": False},
    {"balance_limited": False, "code": "Has Space"},
    {"balance_limited": False, "request_limit_hours": 1.1},
])
def test_us03_contradictory_type_is_refused(leave_env, extra):
    client, _ = leave_env
    body = {"code": "study", "name": "Study leave", **extra}
    assert client.post("/api/leave/types", headers=_headers(client, HR), json=body).status_code == 422


def test_us03_mid_year_policy_applies_next_year_and_leaves_old_requests_alone(leave_env):
    client, db = leave_env
    _add_request(db, DANIEL, "approved", [(date(2099, 3, 2), 8, 0)])
    hr, daniel = _headers(client, HR), _headers(client, DANIEL)
    body = {"type_id": _type_id(db, "annual"), "hours_per_year": 160, "effective_from": "2099-07-01"}
    resp = client.post("/api/leave/policies", headers=hr, json=body)
    assert resp.status_code == 201, resp.text
    this_year = _balance(client, daniel, year=2099)
    assert (this_year["entitlement_hours"], this_year["used_hours"]) == (112, 8)
    assert _balance(client, daniel, year=2100)["entitlement_hours"] == 160
    assert len(client.get("/api/leave/policies", headers=hr).json()) == 3


def test_us03_policy_and_holiday_cannot_be_in_the_past(leave_env):
    _, db = leave_env
    hr = _user_id(db, HR)
    annual, unpaid = _type_id(db, "annual"), _type_id(db, "unpaid")

    def policy(type_id, day):
        payload = LeavePolicyCreateRequest(type_id=type_id, hours_per_year=120, effective_from=day)
        return leave_service.add_policy(db, hr, payload, CTX, today=TODAY)

    def holiday(day):
        return leave_service.add_holiday(db, hr, HolidayCreateRequest(day=day, name="Holiday"), CTX, today=TODAY)

    yesterday = date(2026, 12, 13)
    for refused in (lambda: policy(annual, yesterday), lambda: policy(unpaid, TODAY), lambda: holiday(yesterday)):
        with pytest.raises(HTTPException) as error:
            refused()
        assert error.value.status_code == 422
    assert policy(annual, TODAY).effective_from == TODAY

    added = holiday(TODAY)
    with pytest.raises(HTTPException) as error:
        leave_service.delete_holiday(db, hr, added.id, CTX, today=date(2026, 12, 15))
    assert error.value.status_code == 422
    assert leave_contract.list_holidays(db, start=TODAY, end=TODAY) == {TODAY: "Holiday"}


def test_us03_one_holiday_per_date_and_delete(leave_env):
    client, _ = leave_env
    hr = _headers(client, HR)
    body = {"day": "2099-12-25", "name": "Christmas Day"}
    created = client.post("/api/leave/holidays", headers=hr, json=body)
    assert created.status_code == 201
    assert client.post("/api/leave/holidays", headers=hr, json=body).status_code == 409
    assert client.get("/api/leave/holidays?year=2099", headers=hr).json() == [created.json()]
    url = f"/api/leave/holidays/{created.json()['id']}"
    assert client.delete(url, headers=hr).status_code == 200
    assert client.delete(url, headers=hr).status_code == 404
    assert client.get("/api/leave/holidays?year=2099", headers=hr).json() == []


# ---------- Balances ----------


def test_us04_balance_counts_each_status_and_splits_the_year(leave_env):
    client, db = leave_env
    _add_request(db, DANIEL, "approved", [(date(2026, 12, 31), 8, 0), (date(2027, 1, 1), 8, 0)])
    _add_request(db, DANIEL, "cancellation_requested", [(date(2026, 11, 2), 8, 0)])
    _add_request(db, DANIEL, "pending", [(date(2026, 11, 3), 4, 4)])  # unpaid hours do not count
    _add_request(db, DANIEL, "awaiting_signoff", [(date(2026, 11, 4), 2, 0)])
    for status in ("rejected", "withdrawn", "cancelled"):
        _add_request(db, DANIEL, status, [(date(2026, 11, 5), 8, 0)])
    _add_request(db, DANIEL, "approved", [(date(2026, 11, 6), 8, 0)], code="bereavement")
    _add_request(db, MAYA, "approved", [(date(2026, 11, 6), 6, 0)])

    daniel = _headers(client, DANIEL)
    b = _balance(client, daniel)
    assert [b[k] for k in ("entitlement_hours", "adjustment_hours", "used_hours", "pending_hours", "available_hours")] \
        == [112, 0, 16, 6, 90]
    assert _balance(client, daniel, year=2027)["available_hours"] == 104
    codes = {x["type_code"] for x in client.get("/api/leave/balances/me?year=2026", headers=daniel).json()["balances"]}
    assert codes == {"annual", "sick"}


def test_us04_entitlement_follows_weekly_hours_and_eligibility(leave_env):
    client, _ = leave_env
    assert _balance(client, _headers(client, MAYA))["entitlement_hours"] == 84  # 112 x 30 / 40
    devon = _headers(client, DEVON)
    assert _balance(client, devon)["entitlement_hours"] == 0
    assert client.get("/api/leave/balances/me", headers=devon).json()["paid_leave_eligible"] is False


def test_us04_adjustment_changes_the_balance_and_keeps_its_reason_private(leave_env):
    client, db = leave_env
    hr, daniel_id = _headers(client, HR), _user_id(db, DANIEL)
    body = {"user_id": daniel_id, "type_id": _type_id(db, "annual"), "year": 2026, "hours": -12.25,
            "reason": "Opening balance"}
    resp = client.post("/api/leave/adjustments", headers=hr, json=body)
    assert resp.status_code == 201, resp.text
    assert (resp.json()["hours"], resp.json()["user_name"]) == (-12.25, "Daniel Okafor")
    # A second one reuses the person's lock row.
    assert client.post("/api/leave/adjustments", headers=hr, json={**body, "hours": 4}).status_code == 201
    assert db.scalar(select(func.count()).select_from(LeaveAccount)) == 1
    assert _balance(client, hr, who=daniel_id)["available_hours"] == 103.75
    assert _balance(client, hr, who=daniel_id, year=2027)["available_hours"] == 112
    history = client.get(f"/api/leave/adjustments?user_id={daniel_id}&year=2026", headers=hr).json()
    assert sorted(a["hours"] for a in history) == [-12.25, 4]
    audit = db.scalars(select(SecurityAuditLog).where(SecurityAuditLog.event_type == "leave.balance_adjusted")).all()
    assert len(audit) == 2
    assert not any("Opening" in a.detail + str(a.metadata_json) for a in audit)

    without_reason = {k: v for k, v in body.items() if k != "reason"}
    for bad in (without_reason, {**body, "reason": "   "}, {**body, "hours": 0}, {**body, "hours": 1.1},
                {**body, "type_id": _type_id(db, "unpaid")}):
        assert client.post("/api/leave/adjustments", headers=hr, json=bad).status_code == 422
    assert client.post("/api/leave/adjustments", headers=hr, json={**body, "user_id": "none"}).status_code == 404


def test_us04_who_may_see_a_balance(leave_env):
    client, db = leave_env
    url = f"/api/leave/balances/{_user_id(db, DANIEL)}"
    expected = {
        DANIEL: 200, HR: 200, "amara.sen@surge.global": 200, TECH_MANAGER: 200,
        MAYA: 403, "design.manager@surge.global": 403, "alex.rivera@surge.global": 403,
        "it.manager@surge.global": 403, "elena.vance@surge.global": 403,
    }
    assert {e: client.get(url, headers=_headers(client, e)).status_code for e in expected} == expected
    denied = db.scalar(select(func.count()).where(SecurityAuditLog.event_type == "rbac.denied"))
    assert denied == list(expected.values()).count(403)
    assert client.get("/api/leave/balances/none", headers=_headers(client, MAYA)).status_code == 403
    assert client.get("/api/leave/balances/none", headers=_headers(client, HR)).status_code == 404


@pytest.mark.parametrize("weekly", [40, 30, 20])
def test_us03_named_part_and_the_same_times_cost_the_same(weekly):
    def hours(part, start=None, end=None):
        return calculate_leave(weekly, TODAY, TODAY, (), part, start, end)[0].hours

    assert hours(LeavePart.CUSTOM, time(9), time(13)) == hours(LeavePart.MORNING)
    assert hours(LeavePart.CUSTOM, time(13), time(17)) == hours(LeavePart.AFTERNOON)
    assert hours(LeavePart.CUSTOM, time(8), time(18)) == hours(LeavePart.FULL)


def test_us03_hr_corrects_this_years_policy_and_the_old_hours_are_kept(leave_env):
    client, db = leave_env

    def save(hours, *, today=TODAY):
        payload = LeavePolicyCreateRequest(
            type_id=_type_id(db, "annual"), hours_per_year=Decimal(hours), effective_from=date(TODAY.year, 1, 1)
        )
        leave_service.add_policy(db, _user_id(db, HR), payload, CTX, today=today)

    save(1120)  # a typing mistake
    save(160)
    assert _balance(client, _headers(client, DANIEL))["entitlement_hours"] == 160
    logs = db.scalars(select(SecurityAuditLog).where(SecurityAuditLog.event_type == "leave.policy_corrected")).all()
    assert sorted(log.metadata_json["old_hours"] for log in logs) == [112, 1120]
    with pytest.raises(HTTPException) as last_year:
        save(200, today=date(TODAY.year + 1, 1, 1))
    assert last_year.value.status_code == 422


@pytest.mark.parametrize("weekly", [40, 30, 28, 20])
def test_us03_shorter_custom_period_never_costs_more_than_the_half_day(weekly):
    def hours(part, start=None, end=None):
        return calculate_leave(weekly, TODAY, TODAY, (), part, start, end)[0].hours

    assert hours(LeavePart.CUSTOM, time(13, 15), time(17)) <= hours(LeavePart.AFTERNOON)
    assert hours(LeavePart.CUSTOM, time(9), time(12, 45)) <= hours(LeavePart.MORNING)


def test_us04_hr_cannot_adjust_their_own_balance(leave_env):
    client, db = leave_env
    resp = client.post("/api/leave/adjustments", headers=_headers(client, HR), json={
        "user_id": _user_id(db, HR), "type_id": _type_id(db, "annual"), "year": 2026, "hours": 8, "reason": "More leave"})
    assert resp.status_code == 403
    assert db.scalar(select(func.count()).select_from(LeaveAdjustment)) == 0
