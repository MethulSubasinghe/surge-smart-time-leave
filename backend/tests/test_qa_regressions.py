"""Regressions for bugs found in the Sprint 1 end-to-end QA run (test-evidence/qa-report.md)."""

from datetime import datetime, timedelta

from conftest import _auth, _login

from app.core.dates import business_today
from app.modules.identity.models import User
from app.modules.identity.repository import identity_repo
from app.modules.notifications.models import Notification

ONBOARD = {
    "email": "qa.race@surge.global",
    "full_name": "QA Race",
    "role": "employee",
    "department_code": "design",
    "job_title": "Tester",
    "reason": "QA regression",
}


def test_second_it_approval_of_same_email_is_409_not_500(test_env, monkeypatch):
    """Two IT reviewers approving at once: the loser hits the UNIQUE email, which must be a 409."""
    client, SessionLocal = test_env
    hr = _auth(_login(client, "hr.manager@surge.global")["access_token"])
    it = _auth(_login(client, "it.manager@surge.global")["access_token"])
    req = client.post("/api/account-requests/onboarding", headers=hr, json=ONBOARD)
    assert req.status_code == 201, req.text

    # The race: the other reviewer's account is committed after this reviewer's pre-check saw none.
    db = SessionLocal()
    template = db.query(User).filter_by(email="liam.perera@surge.global").one()
    db.add(User(email=ONBOARD["email"], full_name="QA Race", password_hash=template.password_hash, role="employee",
                department_id=template.department_id, job_title="Tester"))
    db.commit()
    db.close()
    monkeypatch.setattr(identity_repo, "get_user_by_email", lambda db, email: None)

    resp = client.post(f"/api/account-requests/{req.json()['id']}/review", headers=it,
                       json={"decision": "approve", "initial_password": "SurgeValid#2026"})
    assert resp.status_code == 409, resp.text


def test_whitespace_only_line_type_is_refused(test_env):
    client, _ = test_env
    maya = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    today = business_today()
    week = today - timedelta(days=(today.weekday() - 5) % 7)
    sheet = client.get("/api/timesheets/me", params={"week_start": week.isoformat()}, headers=maya).json()
    resp = client.post(
        f"/api/timesheets/{sheet['id']}/lines", headers=maya, json={"day": today.isoformat(), "type": "   ", "hours": 0.25}
    )
    assert resp.status_code == 422, resp.text


def test_notification_times_are_utc_aware(test_env):
    """SQLite returns naive datetimes; the bell parses them with new Date(), so they must carry a zone."""
    client, SessionLocal = test_env
    db = SessionLocal()
    maya = db.query(User).filter_by(email="maya.fernando@surge.global").one()
    db.add(Notification(recipient_user_id=maya.id, event="qa", ref_type="qa", ref_id="qa", message="qa", link="timesheet"))
    db.commit()
    db.close()
    resp = client.get("/api/notifications", headers=_auth(_login(client, "maya.fernando@surge.global")["access_token"]))
    assert resp.status_code == 200, resp.text
    assert datetime.fromisoformat(resp.json()[0]["created_at"]).tzinfo is not None
