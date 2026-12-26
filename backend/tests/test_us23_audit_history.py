"""US23: the history explains decisions and corrections, and nobody can change it."""

from datetime import timedelta

from test_timesheets import MON, add_line, open_week
from test_us05_us06_us11_leave_requests import DANIEL, MAYA, NADIA, SARAH, SECRET, TODAY, env  # noqa: F401 (env: fixture)
from test_us31_access_revocation import KEVIN, grant, queue, remove, review

from app.modules.leave.repository import leave_repo


def history(env, who=KEVIN, **filters):
    resp = env.client.get("/api/security/audit-logs", headers=env.h(who), params={"limit": 250, **filters})
    assert resp.status_code == 200, resp.text
    return resp.json()


def latest(env, event, actor, target):
    """The newest row of this event, with who did it to whom."""
    row = history(env, event_type=event)[0]
    assert (row["actor_user_id"], row["target_user_id"]) == (env.uid(actor), env.uid(target))
    assert row["created_at"]
    return row["metadata_json"]


def test_us23_no_route_can_change_or_delete_history(env):
    # From the OpenAPI document, so it covers every route the app serves.
    paths = {p: set(ops) for p, ops in env.client.app.openapi()["paths"].items() if "audit" in p}
    assert paths == {"/api/security/audit-logs": {"get"}}
    assert env.client.delete("/api/security/audit-logs", headers=env.h(KEVIN)).status_code == 405


def test_us23_profile_change_keeps_only_the_changed_fields_before_and_after(env):
    url = f"/api/users/{env.uid(DANIEL)}"
    resp = env.client.patch(url, headers=env.h(NADIA), json={"job_title": "Lead Engineer", "contract_end_date": "2027-08-31"})
    assert resp.status_code == 200, resp.text
    row = latest(env, "user.updated", NADIA, DANIEL)
    assert row["new"] == {"job_title": "Lead Engineer", "contract_end_date": "2027-08-31"}
    assert set(row["old"]) == set(row["new"]) and row["old"]["contract_end_date"] is None


def test_us23_timesheet_line_change_keeps_the_hours_before(env):
    sheet = open_week(env.client, env.h(MAYA))
    added = add_line(env.client, env.h(MAYA), sheet, MON, 2)
    assert added.status_code == 201, added.text
    line = next(ln for g in added.json()["groups"] for ln in g["lines"])
    resp = env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json={"hours": 3})
    assert resp.status_code == 200, resp.text
    row = latest(env, "timesheet.line_edited", MAYA, MAYA)
    assert (float(row["old_hours"]), float(row["hours"]), row["old_status"]) == (2, 3, line["status"])


def test_us23_leave_correction_and_balance_adjustment_keep_before_and_after_without_the_reason(env, monkeypatch):
    monkeypatch.setattr("app.modules.timesheets.router.business_today", lambda: TODAY)
    started = TODAY
    request = env.request(DANIEL, "annual", started, started + timedelta(days=1))
    assert env.approve(SARAH, request).status_code == 200
    resp = env.client.post("/api/timesheets/leave-corrections", headers=env.h(NADIA), json={
        "leave_request_id": request["id"], "action": "remove_days", "days": [started.isoformat()], "reason": SECRET})
    assert resp.status_code == 200, resp.text
    row = latest(env, "leave.corrected", NADIA, DANIEL)
    assert (row["old"], row["hours"]) == ({"status": "approved", "hours": 16, "unpaid_hours": 0}, 8)

    for hours in (6, -2):
        resp = env.client.post("/api/leave/adjustments", headers=env.h(NADIA), json={
            "user_id": env.uid(DANIEL), "type_id": leave_repo.get_type_by_code(env.db, "annual").id,
            "year": 2027, "hours": hours, "reason": SECRET})
        assert resp.status_code == 201, resp.text
    row = latest(env, "leave.balance_adjusted", NADIA, DANIEL)
    assert (row["old_adjustment_total"], row["hours"], row["new_adjustment_total"]) == (6, -2, 4)
    assert "annual" not in str(row).lower()  # the type of leave (sick leave) is personal too
    assert SECRET not in str(history(env))


def test_us23_a_revoke_can_be_traced_by_its_record(env):
    grant(env)
    remove(env)
    (revoke,) = queue(env)
    assert review(env, revoke["id"], review_note="Removed in GitHub").status_code == 200
    trail = history(env, record_id=revoke["id"])
    assert [(r["event_type"], r["actor_email"]) for r in trail] == [
        ("access_request.approved", KEVIN), ("access_request.revoke_raised", SARAH)]
    assert trail[1]["metadata_json"]["revoke_reason"] == "member_removed"
