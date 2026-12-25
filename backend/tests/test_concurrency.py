"""Two people click at the same time. Needs real row locks, so it runs on PostgreSQL only."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.modules.identity.models import SecurityAuditLog, User
from app.modules.timesheets.models import GroupApproval
from app.modules.timesheets.repository import timesheet_repo
from conftest import TEST_DATABASE_URL, _auth, _login

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="set TEST_DATABASE_URL to a PostgreSQL database")

WEEK = date(2026, 12, 12)


def test_us09_two_simultaneous_approvals_of_one_step_give_one_200_and_one_409(test_env, monkeypatch):
    client, SessionLocal = test_env
    maya = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    sheet = client.get("/api/timesheets/me", params={"week_start": WEEK.isoformat()}, headers=maya).json()
    resp = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=maya, json={"acknowledge_under_cap": True})
    assert resp.status_code == 200, resp.text
    with SessionLocal() as db:
        step = db.query(GroupApproval).filter_by(timesheet_id=sheet["id"]).one()  # no project hours: final only
        step_id, approver_email = step.id, db.get(User, step.approver_user_id).email
    approver = _auth(_login(client, approver_email)["access_token"])

    # Hold each request between reading the steps and deciding, so that without the lock both read "pending".
    list_approvals = timesheet_repo.list_approvals

    def slow_list_approvals(*args, **kwargs):
        steps = list_approvals(*args, **kwargs)
        time.sleep(1)
        return steps

    monkeypatch.setattr(timesheet_repo, "list_approvals", slow_list_approvals)

    def approve(c):
        return c.post(f"/api/timesheets/approvals/{step_id}/approve", headers=approver).status_code

    # A second client so each request has its own event loop; entering it would run the lifespan again.
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(approve, [client, TestClient(client.app)], timeout=30))

    assert codes == [200, 409]
    with SessionLocal() as db:
        assert db.query(SecurityAuditLog).filter_by(event_type="timesheet.approved").count() == 1
