"""In-app work as timesheet evidence (US35): audit actions become `app` evidence and session suggestions."""

from datetime import datetime, timedelta, timezone
from itertools import count

from conftest import _auth, _login
from test_timesheet_suggestions import MON, NOVA, at, build, commit, hours
from test_timesheets import WED, lines_on, maya, open_week  # noqa: F401 (maya: fixture)

from app.core.dates import business_date
from app.modules.identity.models import SecurityAuditLog, User
from app.modules.identity.repository import identity_repo
from app.modules.integrations.models import ActivityLog
from app.modules.projects.models import Project
from app.modules.timesheets.suggestions import EvidenceItem

HR, ALEX, SARAH, MAYA = (
    "hr.manager@surge.global", "alex.rivera@surge.global", "tech.manager@surge.global", "maya.fernando@surge.global")


_ids = count(1)


def app_action(day, hhmm, project=None):
    return EvidenceItem(f"a{next(_ids)}", "app_action", project, at(day, hhmm))


def app_rows(db, email):
    user_id = db.query(User).filter_by(email=email).one().id
    return db.query(ActivityLog).filter_by(user_id=user_id, source="app").all()


# ---------- Suggestion builder (pure) ----------


def test_amaras_onboarding_requests_suggest_one_internal_hour():
    mon = build([app_action(MON, "10:05"), app_action(MON, "10:20"), app_action(MON, "10:40")], weekly=40)[MON]
    (line,) = mon.lines
    # 09:35-10:40 is 65 minutes, nearest quarter 1.0h.
    assert (line.project_id, line.source, line.type, line.hours, line.flags) == (None, "app", "admin", 1, ("estimate",))
    assert len(line.evidence_ids) == 3


def test_app_and_github_points_on_one_project_join_one_session():
    items = [commit(MON, "10:00"), app_action(MON, "10:30", NOVA), app_action(MON, "15:00", NOVA)]
    assert hours(build(items)[MON]) == [
        (NOVA, "github", 1, ("estimate",)),  # 09:30-10:30, counted once
        (NOVA, "app", 0.5, ("estimate",)),  # 2h+ later: its own app-only session
    ]


# ---------- Audit rows -> evidence ----------


def test_hr_onboarding_request_becomes_internal_app_evidence(test_env):
    client, SessionLocal = test_env
    hr = _auth(_login(client, HR)["access_token"])
    resp = client.post("/api/account-requests/onboarding", headers=hr, json={
        "email": "new.hire@surge.global", "full_name": "Kavin Perera", "role": "employee",
        "department_code": "marketing", "job_title": "Content Specialist", "reason": "Planned hire"})
    assert resp.status_code in (200, 201), resp.text

    db = SessionLocal()
    (row,) = app_rows(db, HR)  # the login above is not counted
    audit = db.query(SecurityAuditLog).filter_by(event_type="account_request.onboarding_submitted").one()
    assert (row.external_event_id, row.event_type, row.project_id, row.match_status, row.detail) == (
        f"app:{audit.id}", "app_action", None, "internal", "Onboarding request submitted")
    assert "new.hire" not in row.detail  # the audit detail carries the email; the evidence title does not
    day = business_date(row.occurred_at)
    db.close()
    week_start = day - timedelta(days=(day.weekday() - 5) % 7)  # weeks run Saturday to Friday
    evidence = client.get("/api/integrations/evidence", headers=hr, params={"week_start": week_start.isoformat()})
    assert evidence.status_code == 200, evidence.text
    assert [(e["source"], e["event_type"]) for e in evidence.json()] == [("app", "app_action")]


def test_pm_approval_goes_to_the_managed_project_and_final_approval_to_internal(test_env, maya):
    client, maya_hdrs, ids = maya
    sheet = open_week(client, maya_hdrs)
    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=maya_hdrs,
                       json={"acknowledge_under_cap": True}).status_code == 200
    alex, sarah = (_auth(_login(client, e)["access_token"]) for e in (ALEX, SARAH))
    for item in client.get("/api/timesheets/approvals", headers=alex).json():
        assert client.post(f"/api/timesheets/approvals/{item['id']}/approve", headers=alex, json={}).status_code == 200
    (final,) = client.get("/api/timesheets/approvals", headers=sarah).json()
    assert client.post(f"/api/timesheets/approvals/{final['id']}/approve", headers=sarah, json={}).status_code == 200

    db = test_env[1]()
    alex_projects = {r.project_id for r in app_rows(db, ALEX)}
    assert alex_projects and alex_projects <= {ids["TECH-NOVA"], ids["TECH-ORBIT"]}
    assert all(r.match_status == "matched" for r in app_rows(db, ALEX))
    assert [(r.project_id, r.match_status) for r in app_rows(db, SARAH)] == [(None, "internal")]
    db.close()


def test_a_project_the_actor_does_not_manage_is_internal(test_env):
    db = test_env[1]()
    hr_id = db.query(User).filter_by(email=HR).one().id
    project = db.query(Project).filter(Project.project_manager_id != hr_id).first()
    identity_repo.add_audit_log(db, event_type="access_request.created", status="success", actor_user_id=hr_id,
                                metadata_json={"project_id": project.id})
    db.commit()
    assert [(r.project_id, r.match_status) for r in app_rows(db, HR)] == [(None, "internal")]
    db.close()


def test_excluded_events_failures_and_switched_off_suggestions_make_no_evidence(test_env):
    db = test_env[1]()
    hr_id = db.query(User).filter_by(email=HR).one().id
    for event_type, status in [
        ("auth.login_success", "success"), ("auth.password_changed", "success"), ("user.password_reset", "success"),
        ("privacy.updated", "success"), ("rbac.denied", "denied"), ("timesheet.line_edited", "success"),
        ("timesheet.submitted", "success"), ("external_identity.self_connected", "success"),
        ("project.member_added", "failure"),
    ]:
        identity_repo.add_audit_log(db, event_type=event_type, status=status, actor_user_id=hr_id)
    identity_repo.add_audit_log(db, event_type="user.created", status="success")  # no actor
    identity_repo.get_or_create_privacy(db, hr_id).timesheet_suggestions_enabled = False
    identity_repo.add_audit_log(db, event_type="user.created", status="success", actor_user_id=hr_id)
    db.commit()
    assert app_rows(db, HR) == []
    db.close()


def test_a_failing_handler_never_loses_the_callers_work(test_env, monkeypatch):
    # The audit event fires before the caller commits; a raising handler would roll the caller back.
    from app.modules.integrations import service as integrations_module

    def boom(*_args, **_kwargs):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(integrations_module.projects_contract, "get_project_summary", boom)
    db = test_env[1]()
    hr_id = db.query(User).filter_by(email=HR).one().id
    identity_repo.add_audit_log(db, event_type="project.member_added", status="success", actor_user_id=hr_id,
                                metadata_json={"project_id": "x"})
    db.commit()
    assert db.query(SecurityAuditLog).filter_by(event_type="project.member_added", actor_user_id=hr_id).count() == 1
    assert app_rows(db, HR) == []
    db.close()


def test_approver_sees_only_the_app_label_and_hours(test_env, maya):
    client, maya_hdrs, _ = maya
    db = test_env[1]()
    maya_id = db.query(User).filter_by(email=MAYA).one().id
    db.add(ActivityLog(source="app", external_event_id="app:t1", event_type="app_action", occurred_at=at(WED, "16:30"),
                       detail="private title", user_id=maya_id, project_id=None, match_status="internal"))
    db.commit()
    db.close()
    sheet = open_week(client, maya_hdrs)
    assert [ln["hours"] for ln in lines_on(sheet, WED) if ln["source"] == "app"] == [0.5]
    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=maya_hdrs,
                       json={"acknowledge_under_cap": True}).status_code == 200

    alex = _auth(_login(client, ALEX)["access_token"])
    for item in client.get("/api/timesheets/approvals", headers=alex).json():  # PM groups come first
        assert client.post(f"/api/timesheets/approvals/{item['id']}/approve", headers=alex, json={}).status_code == 200
    resp = client.get("/api/timesheets/approvals", headers=_auth(_login(client, SARAH)["access_token"]))
    assert "private title" not in resp.text and "evidence_ids" not in resp.text and '"detail"' not in resp.text
    internal = [ln for item in resp.json() for g in item["groups"] if g["project_id"] is None for ln in g["lines"]]
    assert [(ln["source_label"], ln["hours"]) for ln in internal] == [("from app activity", 0.5)]
