"""Phase 2 backlog behaviour: US16-04, US17-07, US10 reopen, US21 close, US30 correction, US23-01, US15-01, notices."""

from datetime import timedelta

from conftest import _auth, _login
from test_approvals_notifications import ALEX, MAYA, SARAH, approvals, decide, notes, submit
from test_timesheets import TUE, WED, add_line, lines_on, log, maya, open_week  # noqa: F401 (maya: fixture)

from app.core.dates import business_today
from app.modules.identity.models import SecurityAuditLog, User
from app.modules.integrations.models import ActivityLog, DiscardedEventCount
from app.modules.projects.contracts import projects_contract

ELENA, KEVIN, PRIYA = "elena.vance@surge.global", "kevin.rodrigo@surge.global", "priya.nair@surge.global"


def login(client, email):
    return _auth(_login(client, email)["access_token"])


def user_id(test_env, email):
    db = test_env[1]()
    uid = db.query(User).filter_by(email=email).one().id
    db.close()
    return uid


def audit_rows(test_env, event_type):
    db = test_env[1]()
    rows = db.query(SecurityAuditLog).filter_by(event_type=event_type).all()
    db.close()
    return rows


def test_us16_04_evidence_marked_internal_is_suggested_on_internal(test_env, maya):
    client, headers, _ = maya
    db = test_env[1]()
    row = log(user_id(test_env, MAYA), None, "commit", WED, "10:00", match_status="needs_project")
    db.add(row)
    db.commit()
    evidence_id = row.id
    db.close()
    url = f"/api/integrations/evidence/{evidence_id}/assign"

    assert client.post(url, headers=headers, json={"internal": True, "dismiss": True}).status_code == 422
    done = client.post(url, headers=headers, json={"internal": True})
    assert done.status_code == 200, done.text
    assert (done.json()["match_status"], done.json()["project_id"]) == ("internal", None)

    internal = next(g for g in open_week(client, headers)["groups"] if g["project_id"] is None)
    assert [(ln["day"], ln["source"], ln["evidence_ids"]) for ln in internal["lines"]] == [
        (WED.isoformat(), "github", [evidence_id])]


def test_us17_07_unknown_account_counts_are_it_only(test_env):
    client, SessionLocal = test_env
    today = business_today()
    db = SessionLocal()
    db.add_all([DiscardedEventCount(day=today - timedelta(days=1), source="github", count=3),
                DiscardedEventCount(day=today - timedelta(days=40), source="jira", count=1)])
    db.commit()
    db.close()
    kevin = login(client, KEVIN)

    recent = client.get("/api/integrations/unknown-accounts", headers=kevin)
    assert recent.status_code == 200, recent.text
    assert recent.json() == [{"day": (today - timedelta(days=1)).isoformat(), "source": "github", "count": 3}]
    older = client.get("/api/integrations/unknown-accounts", headers=kevin,
                       params={"since": (today - timedelta(days=50)).isoformat()})
    assert [r["count"] for r in older.json()] == [3, 1]
    assert client.get("/api/integrations/unknown-accounts", headers=login(client, SARAH)).status_code == 403
    assert audit_rows(test_env, "rbac.denied")


def test_us10_final_approver_reopens_an_approved_sheet(test_env, maya):
    client, maya_hdrs, _ = maya
    sheet = open_week(client, maya_hdrs)
    submit(client, maya_hdrs, sheet)
    alex, sarah, elena = login(client, ALEX), login(client, SARAH), login(client, ELENA)
    url = f"/api/timesheets/{sheet['id']}/reopen"
    assert client.post(url, headers=elena, json={"reason": "Too early"}).status_code == 409  # not approved yet
    assert client.post(url, headers=sarah, json={"reason": "Too early"}).status_code == 409  # her step is still pending
    assert audit_rows(test_env, "rbac.denied") == []  # a conflict, not a permission failure
    for item in approvals(client, alex):
        assert decide(client, alex, item["id"]).status_code == 200
    (final,) = approvals(client, sarah)
    assert decide(client, sarah, final["id"]).status_code == 200

    assert client.post(url, headers=alex, json={"reason": "x"}).status_code == 403  # a PM is not the final approver
    assert client.post(url, headers=maya_hdrs, json={"reason": "x"}).status_code == 403  # nor is the employee
    assert client.post(url, headers=sarah, json={"reason": "   "}).status_code == 422
    reason = "Friday's client call was billed to Orbit, please move it."
    done = client.post(url, headers=sarah, json={"reason": reason})
    assert done.status_code == 200, done.text
    assert (done.json()["decision"], done.json()["timesheet_status"]) == ("reopened", "returned")
    assert "groups" not in done.json()

    reopened = open_week(client, maya_hdrs)
    assert (reopened["status"], reopened["return_reason"]) == ("returned", reason)
    line = lines_on(reopened, TUE)[0]
    assert client.patch(f"/api/timesheets/lines/{line['id']}", headers=maya_hdrs, json={"note": "moved"}).status_code == 200
    (notice,) = notes(client, maya_hdrs, "timesheets.reopened")
    assert reason in notice["message"] and notice["link"] == "timesheet"
    (row,) = audit_rows(test_env, "timesheet.reopened")
    assert row.target_user_id == reopened["user_id"] and reason in row.detail

    submit(client, maya_hdrs, reopened)  # the chain restarts with the PM
    assert approvals(client, alex) and approvals(client, sarah) == []

    for item in approvals(client, alex):  # approved again, then Leadership reopens it
        assert decide(client, alex, item["id"]).status_code == 200
    (final,) = approvals(client, sarah)
    assert decide(client, sarah, final["id"]).status_code == 200
    again = client.post(url, headers=elena, json={"reason": "Leadership audit found a billing error."})
    assert again.status_code == 200, again.text
    assert (again.json()["decision"], again.json()["timesheet_status"]) == ("reopened", "returned")


def test_us10_approved_history_for_the_final_approver_and_leadership(test_env, maya):
    client, maya_hdrs, _ = maya
    sheet = open_week(client, maya_hdrs)
    submit(client, maya_hdrs, sheet)
    alex, sarah, elena = login(client, ALEX), login(client, SARAH), login(client, ELENA)
    url = "/api/timesheets/approvals"
    pending = approvals(client, alex)
    assert pending and {i["user_id"] for i in pending} == {user_id(test_env, MAYA)}
    for item in pending:
        assert decide(client, alex, item["id"]).status_code == 200
    (final,) = approvals(client, sarah)
    assert decide(client, sarah, final["id"]).status_code == 200

    def approved(headers):
        resp = client.get(url, headers=headers, params={"status": "approved"})
        assert resp.status_code == 200, resp.text
        return resp.json()

    (mine,) = approved(sarah)
    assert (mine["id"], mine["timesheet_id"], mine["stage"], mine["status"], mine["user_id"]) == (
        final["id"], sheet["id"], "final", "approved", user_id(test_env, MAYA))
    assert [i["id"] for i in approved(elena)] == [final["id"]]  # Leadership sees every approved sheet
    assert approved(alex) == []  # a PM is not the final approver
    assert approvals(client, sarah) == []  # the default is still the pending queue
    assert client.get(url, headers=sarah, params={"status": "returned"}).status_code == 422

    assert client.post(f"/api/timesheets/{sheet['id']}/reopen", headers=sarah, json={"reason": "Wrong project"}).status_code == 200
    assert approved(sarah) == [] and approved(elena) == []


def test_us21_closing_a_project_ends_memberships_and_cancels_requests(test_env, maya):
    client, _, ids = maya
    nova = ids["TECH-NOVA"]
    alex, sarah = login(client, ALEX), login(client, SARAH)
    staging = next(r for r in client.get(f"/api/projects/{nova}/resources", headers=alex).json()
                   if r["ref"] == "nova-staging")
    maya_id = user_id(test_env, MAYA)
    req = client.post(f"/api/projects/{nova}/access-requests", headers=alex,
                      json={"resource_id": staging["id"], "target_user_id": maya_id})
    assert req.status_code == 201, req.text
    url = f"/api/projects/{nova}/close"

    assert client.post(url, headers=alex, json={"reason": "Delivered"}).status_code == 403
    assert client.post(url, headers=login(client, ELENA), json={"reason": "Delivered"}).status_code == 403  # US21: sector manager only
    assert client.post(url, headers=login(client, "design.manager@surge.global"), json={"reason": "Delivered"}).status_code == 403
    closed = client.post(url, headers=sarah, json={"reason": "Delivered to the client"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert client.post(url, headers=sarah, json={"reason": "Again"}).status_code == 409

    today = business_today()
    (membership,) = [m for m in client.get(f"/api/projects/{nova}/members", headers=sarah).json() if m["user_id"] == maya_id]
    assert (membership["status"], membership["end_date"]) == ("ended", today.isoformat())
    db = test_env[1]()
    assert projects_contract.is_member(db, user_id=maya_id, project_id=nova, on_date=today)
    assert not projects_contract.is_member(db, user_id=maya_id, project_id=nova, on_date=today + timedelta(days=1))
    db.close()
    (cancelled,) = client.get(f"/api/projects/{nova}/access-requests", headers=alex).json()
    assert cancelled["status"] == "cancelled"
    daniel_id = user_id(test_env, "daniel.okafor@surge.global")  # Technology, not on Nova: only "closed" can refuse him
    assert client.post(f"/api/projects/{nova}/members", headers=sarah, json={"user_id": daniel_id}).status_code == 409
    assert client.post(f"/api/projects/{nova}/resources", headers=alex,
                       json={"kind": "workspace", "ref": "nova-new"}).status_code == 409
    assert client.post(f"/api/projects/{nova}/access-requests", headers=alex,
                       json={"resource_id": staging["id"], "target_user_id": maya_id}).status_code == 409
    assert audit_rows(test_env, "project.closed")


def test_us30_it_corrects_a_recorded_tool_account(test_env, maya):
    client, _, _ = maya
    kevin, maya_id = login(client, KEVIN), user_id(test_env, MAYA)
    listed = client.get("/api/external-identities", headers=kevin, params={"user_id": maya_id})
    assert listed.status_code == 200, listed.text
    github = next(i for i in listed.json() if i["provider"] == "github")
    assert client.get("/api/external-identities", headers=login(client, ALEX), params={"user_id": maya_id}).status_code == 403

    url = f"/api/external-identities/{github['id']}"
    assert client.patch(url, headers=login(client, ALEX), json={"handle": "maya-real"}).status_code == 403
    assert client.patch(url, headers=kevin, json={}).status_code == 422
    assert client.patch(url, headers=kevin, json={"handle": "DEMO-Priya"}).status_code == 409  # Priya's, any case
    fixed = client.patch(url, headers=kevin, json={"handle": " @Maya-Real ", "email": "Maya.Real@example.com"})
    assert fixed.status_code == 200, fixed.text
    assert (fixed.json()["handle"], fixed.json()["email"]) == ("maya-real", "maya.real@example.com")
    db = test_env[1]()
    assert projects_contract.find_user_by_external_handle(db, provider="github", handle="Maya-Real") == maya_id
    db.close()

    priya_github = next(i for i in client.get("/api/external-identities", headers=kevin,
                                              params={"user_id": user_id(test_env, PRIYA)}).json()
                        if i["provider"] == "github")
    clash = client.patch(f"/api/external-identities/{priya_github['id']}", headers=kevin,
                         json={"email": "maya.real@example.com"})
    assert clash.status_code == 409
    (row,) = audit_rows(test_env, "external_identity.corrected")
    assert row.target_user_id == maya_id


def test_us23_01_audit_log_filters_by_employee_record_and_date(test_env, maya):
    client, maya_hdrs, ids = maya
    sheet = open_week(client, maya_hdrs)
    assert add_line(client, maya_hdrs, sheet, WED, 1, project_id=ids["TECH-ORBIT"], type_="training").status_code == 201
    elena, maya_id = login(client, ELENA), user_id(test_env, MAYA)

    def fetch(**params):
        resp = client.get("/api/security/audit-logs", headers=elena, params=params)
        assert resp.status_code == 200, resp.text
        return resp.json()

    (by_person,) = fetch(target_user_id=maya_id, event_type="timesheet.line_added")
    assert by_person["detail"] == f"Added 1h of training on {WED.isoformat()} to TECH-ORBIT"
    assert [r["id"] for r in fetch(record_id=sheet["id"])] == [by_person["id"]]
    assert by_person["id"] in [r["id"] for r in fetch(record_id=ids["TECH-ORBIT"])]
    today = business_today()
    assert by_person["id"] in [r["id"] for r in fetch(since=today.isoformat(), until=today.isoformat())]
    assert fetch(since=(today + timedelta(days=1)).isoformat()) == []
    assert fetch(until=(today - timedelta(days=1)).isoformat(), target_user_id=maya_id) == []


def test_us15_01_sources_show_own_imports_and_demo_data(test_env, maya):
    client, maya_hdrs, _ = maya
    db = test_env[1]()
    db.add(log(user_id(test_env, MAYA), None, "issue_transition", TUE, "09:00", key="demo-NOVA-9",
               status_to="Review", match_status="needs_project"))  # replayed rows carry ":demo-"
    db.commit()
    db.close()

    sources = {s["source"]: s for s in client.get("/api/integrations/sources/me", headers=maya_hdrs).json()}
    assert set(sources) == {"calendar", "github", "jira"}
    assert all(s["enabled"] and s["fields_collected"] and s["purpose"] for s in sources.values())
    assert sources["github"]["last_import_at"] and not sources["github"]["has_demo_data"]
    assert sources["jira"]["has_demo_data"]
    liam = {s["source"]: s for s in client.get("/api/integrations/sources/me",
                                                 headers=login(client, "liam.perera@surge.global")).json()}
    assert liam["github"]["last_import_at"] is None  # own data only


def test_sector_manager_hears_leadership_decision_and_pm_hears_rejection_reason(test_env, maya):
    client, _, ids = maya
    sarah, elena, alex = login(client, SARAH), login(client, ELENA), login(client, ALEX)
    alex_id = user_id(test_env, ALEX)
    for code in ("tech-vega", "tech-lyra"):
        created = client.post("/api/projects", headers=sarah, json={
            "code": code, "name": f"{code} project", "project_manager_id": alex_id, "justification": "Signed SOW."})
        assert created.status_code == 201, created.text
        decision = {"decision": "approve"} if code == "tech-vega" else {"decision": "reject", "review_note": "No budget"}
        assert client.post(f"/api/projects/{created.json()['id']}/review", headers=elena, json=decision).status_code == 200
    (approved,) = notes(client, sarah, "projects.project_approved")
    (rejected,) = notes(client, sarah, "projects.project_rejected")
    assert "TECH-VEGA" in approved["message"] and approved["ref_type"] == "project"
    assert "TECH-LYRA" in rejected["message"] and "No budget" in rejected["message"]

    nova = ids["TECH-NOVA"]
    staging = next(r for r in client.get(f"/api/projects/{nova}/resources", headers=alex).json()
                   if r["ref"] == "nova-staging")
    req = client.post(f"/api/projects/{nova}/access-requests", headers=alex,
                      json={"resource_id": staging["id"], "target_user_id": user_id(test_env, MAYA)}).json()
    assert client.post(f"/api/access-requests/{req['id']}/review", headers=login(client, KEVIN),
                       json={"decision": "reject", "review_note": "VPN account pending"}).status_code == 200
    (to_alex,) = notes(client, alex, "projects.access_rejected")
    assert "nova-staging" in to_alex["message"] and "VPN account pending" in to_alex["message"]
