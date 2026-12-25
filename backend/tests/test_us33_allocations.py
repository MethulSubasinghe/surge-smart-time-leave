"""Weekly project allocations and variance reasons (US33)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from test_approvals_notifications import ALEX, MAYA, SARAH, approvals, decide, login
from test_timesheets import FRI, MON, THU, WED, WEEK, add_line, maya, open_week  # noqa: F401 (maya: fixture)

from app.modules.identity.models import SecurityAuditLog, User
from app.modules.projects.models import ProjectAllocation, ProjectMembership
from app.modules.timesheets.models import VarianceSetting
from app.modules.timesheets.service import _needs_reason

LEADER, HR, OTHER_PM = "elena.vance@surge.global", "hr.manager@surge.global", "nina.kaur@surge.global"


def get_plan(client, headers, project_id, week=WEEK):
    return client.get(f"/api/projects/{project_id}/allocations", params={"week_start": str(week)}, headers=headers)


def put_plan(client, headers, project_id, items, week=WEEK):
    return client.put(f"/api/projects/{project_id}/allocations", params={"week_start": str(week)}, headers=headers,
                      json=[{"user_id": u, "hours": h} for u, h in items])


def send(client, headers, sheet, **reasons):
    return client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers,
                       json={"acknowledge_under_cap": True, "variance_reasons": reasons})


def rows(test_env, model, **where):
    db = test_env[1]()
    found = db.query(model).filter_by(**where).all()
    db.close()
    return found


@pytest.fixture()
def plan(test_env, maya):
    """(client, Maya's headers, Alex's headers (PM of Nova and Orbit), project ids, Maya's id)"""
    client, maya_hdrs, ids = maya
    (user,) = rows(test_env, User, email=MAYA)
    return client, maya_hdrs, login(client, ALEX), ids, user.id


@pytest.mark.parametrize("allocated, actual, needed", [
    (12, 9, True),  # 25%
    (10, 8, False), (10, 12, False),  # exactly 20%
    (40, 36, False), (40, 35.75, True),  # 4h exactly, then just over
    (0, 4, False), (0, 4.25, True), (0, 0, False),  # no percentage of zero
    (3, 0, True),
])
def test_us33_more_than_either_limit_needs_a_reason(allocated, actual, needed):
    limits = VarianceSetting(id=1, hours=Decimal(4), percent=20)
    assert _needs_reason(Decimal(allocated), Decimal(str(actual)), limits) is needed


def test_us33_set_zero_change_and_clear_are_audited(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    nova, orbit = ids["TECH-NOVA"], ids["TECH-ORBIT"]
    member = {"user_id": maya_id, "user_name": "Maya Fernando", "hours": None, "weekly_capacity_hours": 30.0,
              "total_allocated_hours": 0.0}
    assert get_plan(client, alex, nova).json() == {"project_id": nova, "week_start": str(WEEK), "members": [member]}

    assert put_plan(client, alex, orbit, [(maya_id, 8)]).status_code == 200
    resp = put_plan(client, alex, nova, [(maya_id, 12.25)])
    assert resp.status_code == 200, resp.text
    assert resp.json()["members"] == [{**member, "hours": 12.25, "total_allocated_hours": 20.25}]
    mine = client.get("/api/me/allocations", params={"week_start": str(WEEK)}, headers=maya_hdrs).json()
    assert mine == [
        {"project_id": nova, "project_code": "TECH-NOVA", "project_name": "Nova", "hours": 12.25},
        {"project_id": orbit, "project_code": "TECH-ORBIT", "project_name": "Orbit", "hours": 8.0},
    ]
    for hours in (12.25, 0, None, None):  # repeats change nothing and add no history
        resp = put_plan(client, alex, nova, [(maya_id, hours)])
        assert resp.status_code == 200 and resp.json()["members"][0]["hours"] == hours
    assert rows(test_env, ProjectAllocation, project_id=nova) == []
    history = [(a.metadata_json["old_hours"], a.metadata_json["new_hours"], a.detail.split(": ")[1])
               for a in rows(test_env, SecurityAuditLog, event_type="project.allocation_changed", target_user_id=maya_id)
               if a.metadata_json["project_id"] == nova]
    assert sorted(history, key=str) == sorted([
        (None, 12.25, "not set -> 12.25h"), (12.25, 0, "12.25h -> 0h"), (0, None, "0h -> not set")], key=str)
    # Another week is untouched.
    assert get_plan(client, alex, orbit, WEEK + timedelta(days=7)).json()["members"][0]["hours"] is None


def test_us33_only_the_projects_own_pm_sets_and_members_do_not_see_the_team(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    nova = ids["TECH-NOVA"]
    for email in (OTHER_PM, SARAH, LEADER, MAYA):
        assert put_plan(client, login(client, email), nova, [(maya_id, 5)]).status_code == 403, email
    assert rows(test_env, ProjectAllocation) == []
    for email, expected in ((ALEX, 200), (SARAH, 200), (LEADER, 200), (OTHER_PM, 403), (MAYA, 403), (HR, 403),
                            ("design.manager@surge.global", 403)):
        assert get_plan(client, login(client, email), nova).status_code == expected, email


def test_us33_bad_input_saves_nothing(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    nova = ids["TECH-NOVA"]
    for hours in (-1, 60.25, 1.1, "NaN"):
        assert put_plan(client, alex, nova, [(maya_id, hours)]).status_code == 422, hours
    (daniel,) = rows(test_env, User, email="daniel.okafor@surge.global")  # not on Nova
    assert put_plan(client, alex, nova, [(maya_id, 5), (daniel.id, 5)]).status_code == 422
    assert put_plan(client, alex, nova, [(maya_id, 5), (maya_id, 6)]).status_code == 422
    url = f"/api/projects/{nova}/allocations?week_start={WEEK}"
    assert client.put(url, headers=alex, json=[{"user_id": maya_id}]).status_code == 422  # hours left out
    assert put_plan(client, alex, nova, [(maya_id, 5)], week=MON).status_code == 422
    assert get_plan(client, alex, nova, MON).status_code == 422
    assert client.get("/api/me/allocations", params={"week_start": str(MON)}, headers=maya_hdrs).status_code == 422
    assert rows(test_env, ProjectAllocation) == []


def test_us33_members_are_those_of_the_week_and_a_closed_project_is_frozen(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    nova = ids["TECH-NOVA"]
    db = test_env[1]()
    daniel = db.query(User).filter_by(email="daniel.okafor@surge.global").one().id
    # Left on Monday and came back on Thursday: one person, once.
    db.add_all([ProjectMembership(project_id=nova, user_id=daniel, start_date=s, end_date=e, created_by_user_id=maya_id)
                for s, e in ((MON, MON), (THU, FRI))])
    db.commit()
    names = lambda week: [m["user_name"] for m in get_plan(client, alex, nova, week).json()["members"]]
    assert names(WEEK) == ["Daniel Okafor", "Maya Fernando"]
    assert names(WEEK + timedelta(days=7)) == ["Maya Fernando"]

    # Hours planned ahead stop counting once the membership ends.
    far = date(2030, 1, 5)
    assert put_plan(client, alex, nova, [(maya_id, 10)], week=far).status_code == 200
    closed = client.post(f"/api/projects/{nova}/close", headers=login(client, SARAH), json={"reason": "Finished early"})
    assert closed.status_code == 200, closed.text
    assert client.get("/api/me/allocations", params={"week_start": str(far)}, headers=maya_hdrs).json() == []
    assert put_plan(client, alex, nova, [(maya_id, 5)]).status_code == 409


def test_us33_submission_asks_for_reasons_and_approvers_see_their_own(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    nova, orbit = ids["TECH-NOVA"], ids["TECH-ORBIT"]
    put_plan(client, alex, nova, [(maya_id, 12)])
    put_plan(client, alex, orbit, [(maya_id, 6)])
    sheet = open_week(client, maya_hdrs)  # Tuesday already holds 5.25h of Nova
    assert add_line(client, maya_hdrs, sheet, WED, 3.75, project_id=nova).status_code == 201
    sheet = open_week(client, maya_hdrs)
    assert [(a["name"], a["allocated_hours"], a["actual_hours"], a["variance_reason"]) for a in sheet["allocations"]] == [
        ("Nova", 12.0, 9.0, None), ("Orbit", 6.0, 0.0, None)]

    projects = [{"project_id": nova, "name": "Nova", "allocated": 12.0, "actual": 9.0},
                {"project_id": orbit, "name": "Orbit", "allocated": 6.0, "actual": 0.0}]
    both = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=maya_hdrs, json={})
    assert both.status_code == 422
    assert both.json()["detail"]["projects"] == projects and len(both.json()["detail"]["days"]) == 5
    blank = send(client, maya_hdrs, sheet, **{nova: "Waiting for the client", orbit: "   "})
    assert blank.status_code == 422
    assert (blank.json()["detail"]["days"], blank.json()["detail"]["projects"]) == ([], projects[1:])

    done = send(client, maya_hdrs, sheet, **{nova: "Waiting for the client", orbit: "Moved to next week"})
    assert done.status_code == 200, done.text
    # A later change by the PM does not alter the submitted sheet.
    assert put_plan(client, alex, nova, [(maya_id, 9)]).status_code == 200
    items = {i["allocations"][0]["name"]: i for i in approvals(client, alex)}
    seen = {name: [(a["allocated_hours"], a["actual_hours"], a["variance_reason"]) for a in i["allocations"]]
            for name, i in items.items()}
    assert seen == {"Nova": [(12.0, 9.0, "Waiting for the client")], "Orbit": [(6.0, 0.0, "Moved to next week")]}
    assert items["Orbit"]["groups"] == []  # no hours logged, but its PM still gets the reason

    # Returned: live allocations again, and the new submission replaces the old reasons.
    assert decide(client, alex, items["Nova"]["id"], "return", reason="Check Wednesday").status_code == 200
    again = open_week(client, maya_hdrs)
    assert [(a["allocated_hours"], a["variance_reason"]) for a in again["allocations"]] == [
        (9.0, "Waiting for the client"), (6.0, "Moved to next week")]
    assert send(client, maya_hdrs, again, **{orbit: "Client cancelled"}).status_code == 200
    for item in approvals(client, alex):
        assert decide(client, alex, item["id"]).status_code == 200
    (final,) = approvals(client, login(client, SARAH))
    assert [(a["name"], a["allocated_hours"], a["variance_reason"]) for a in final["allocations"]] == [
        ("Nova", 9.0, None), ("Orbit", 6.0, "Client cancelled")]


def test_us33_not_set_asks_nothing_and_is_not_zero(plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    sheet = open_week(client, maya_hdrs)
    assert [(a["name"], a["allocated_hours"], a["actual_hours"]) for a in sheet["allocations"]] == [("Nova", None, 5.25)]
    assert send(client, maya_hdrs, sheet).status_code == 200
    (item,) = approvals(client, alex)
    assert item["allocations"][0]["allocated_hours"] is None


def test_us33_hr_changes_the_limits(test_env, plan):
    client, maya_hdrs, alex, ids, maya_id = plan
    url, hr = "/api/settings/variance", login(client, HR)
    assert client.get(url, headers=hr).json() == {"hours": 4.0, "percent": 20}
    for headers in (alex, maya_hdrs, login(client, LEADER)):
        assert client.get(url, headers=headers).status_code == 403
        assert client.put(url, headers=headers, json={"hours": 1, "percent": 1}).status_code == 403
    for bad in ({"hours": -1, "percent": 20}, {"hours": 4, "percent": 101}, {"hours": 4}):
        assert client.put(url, headers=hr, json=bad).status_code == 422, bad

    put_plan(client, alex, ids["TECH-NOVA"], [(maya_id, 8)])  # actual 5.25h: 34% under
    sheet = open_week(client, maya_hdrs)
    assert send(client, maya_hdrs, sheet).status_code == 422
    for percent in (30, 50):  # the first save creates the row, the second changes it
        resp = client.put(url, headers=hr, json={"hours": 5, "percent": percent})
        assert resp.status_code == 200 and resp.json() == {"hours": 5.0, "percent": percent}
    assert client.get(url, headers=hr).json() == {"hours": 5.0, "percent": 50}
    assert len(rows(test_env, SecurityAuditLog, event_type="settings.variance_changed")) == 2
    assert send(client, maya_hdrs, sheet).status_code == 200
