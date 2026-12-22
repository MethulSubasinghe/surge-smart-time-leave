"""Approval chain, approver privacy and notifications (US10, US11, US23): TC-22 to TC-25."""

from datetime import date

from conftest import _auth, _login
from test_timesheets import MON, TUE, WED, add_line, lines_on, maya, open_week  # noqa: F401 (maya: fixture)

from app.core.events import DomainEvent, event_bus
from app.main import create_app
from app.modules.identity.models import SecurityAuditLog, User
from app.modules.notifications.service import _SUBSCRIBERS
from app.modules.timesheets.service import _on_pm_reassigned
from app.modules.projects.models import Project, ProjectMembership
from app.modules.timesheets.models import GroupApproval
from app.seed import seed_demo_world


def login(client, email):
    return _auth(_login(client, email)["access_token"])


def submit(client, headers, sheet):
    resp = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json={"acknowledge_under_cap": True})
    assert resp.status_code == 200, resp.text
    return resp.json()


def approvals(client, headers):
    resp = client.get("/api/timesheets/approvals", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def decide(client, headers, approval_id, action="approve", **body):
    return client.post(f"/api/timesheets/approvals/{approval_id}/{action}", headers=headers, json=body)


def notes(client, headers, event):
    resp = client.get("/api/notifications", headers=headers)
    assert resp.status_code == 200, resp.text
    return [n for n in resp.json() if n["event"] == event]


def steps(test_env, timesheet_id):
    db = test_env[1]()
    rows = [(r.id, r.project_id, r.decision) for r in db.query(GroupApproval).filter_by(timesheet_id=timesheet_id)]
    db.close()
    return rows


def audit_events(test_env, prefix):
    db = test_env[1]()
    events = [e for (e,) in db.query(SecurityAuditLog.event_type).filter(SecurityAuditLog.event_type.like(f"{prefix}%"))]
    db.close()
    return sorted(events)


ALEX, SARAH, MAYA = "alex.rivera@surge.global", "tech.manager@surge.global", "maya.fernando@surge.global"


def test_tc22_every_pm_group_then_the_sector_manager_locks_the_sheet(test_env, maya):
    client, maya_hdrs, ids = maya
    sheet = open_week(client, maya_hdrs)
    assert add_line(client, maya_hdrs, sheet, WED, 1, project_id=ids["TECH-ORBIT"], type_="training").status_code == 201
    submit(client, maya_hdrs, sheet)
    alex, sarah = login(client, ALEX), login(client, SARAH)

    alex_items = sorted(approvals(client, alex), key=lambda i: i["groups"][0]["name"])
    assert [(i["stage"], [g["name"] for g in i["groups"]]) for i in alex_items] == [
        ("project", ["Nova"]), ("project", ["Orbit"])]
    assert alex_items[0]["employee_name"] == "Maya Fernando"
    assert approvals(client, sarah) == []  # Sarah sees the sheet only after every PM
    (final_id,) = [sid for sid, project_id, _ in steps(test_env, sheet["id"]) if project_id is None]
    assert decide(client, sarah, final_id).status_code == 409

    nova, orbit = alex_items
    first = decide(client, alex, nova["id"])
    assert first.status_code == 200 and first.json()["timesheet_status"] == "submitted"
    assert decide(client, sarah, final_id).status_code == 409  # Orbit still pending
    second = decide(client, alex, orbit["id"])
    assert second.json()["timesheet_status"] == "pm_approved"
    assert decide(client, alex, nova["id"]).status_code == 409  # already decided

    (item,) = approvals(client, sarah)
    assert (item["id"], item["stage"]) == (final_id, "final")
    assert [g["name"] for g in item["groups"]] == ["Nova", "Orbit"]
    done = decide(client, sarah, final_id)
    assert done.status_code == 200 and done.json()["timesheet_status"] == "approved"

    # Locked
    line = lines_on(sheet, TUE)[0]
    assert client.patch(f"/api/timesheets/lines/{line['id']}", headers=maya_hdrs, json={"hours": 1}).status_code == 409
    assert open_week(client, maya_hdrs)["status"] == "approved"
    assert approvals(client, sarah) == [] and approvals(client, alex) == []

    # History and notifications: Alex once for the submission (two groups), Sarah once when ready, Maya once.
    assert audit_events(test_env, "timesheet.") == sorted(
        ["timesheet.line_added", "timesheet.submitted", "timesheet.group_approved", "timesheet.group_approved",
         "timesheet.approved"])
    (to_alex,) = notes(client, alex, "timesheets.submitted")
    (to_sarah,) = notes(client, sarah, "timesheets.pm_approved")
    (to_maya,) = notes(client, maya_hdrs, "timesheets.approved")
    assert (to_alex["link"], to_sarah["link"], to_maya["link"]) == ("approvals", "approvals", "timesheet")
    assert "Maya Fernando" in to_sarah["message"]


def test_tc23_return_needs_a_reason_and_resubmission_restarts_the_chain(test_env, maya):
    client, maya_hdrs, _ = maya
    sheet = open_week(client, maya_hdrs)
    submit(client, maya_hdrs, sheet)
    alex = login(client, ALEX)
    (item,) = approvals(client, alex)

    assert decide(client, alex, item["id"], "return").status_code == 422
    assert decide(client, alex, item["id"], "return", reason="   ").status_code == 422
    reason = "Tuesday afternoon was Orbit work, please move it."
    ret = decide(client, alex, item["id"], "return", reason=reason)
    assert ret.status_code == 200 and ret.json()["timesheet_status"] == "returned"
    assert {d for _, _, d in steps(test_env, sheet["id"])} == {"returned", "superseded"}

    (to_maya,) = notes(client, maya_hdrs, "timesheets.returned")
    assert reason in to_maya["message"] and to_maya["link"] == "timesheet"
    reopened = open_week(client, maya_hdrs)
    assert (reopened["status"], reopened["return_reason"]) == ("returned", reason)
    line = lines_on(reopened, TUE)[0]
    assert client.patch(f"/api/timesheets/lines/{line['id']}", headers=maya_hdrs, json={"note": "moved"}).status_code == 200
    assert decide(client, alex, item["id"]).status_code == 409  # the old chain is gone

    assert submit(client, maya_hdrs, reopened)["return_reason"] == ""  # the old reason goes with the old chain
    (fresh,) = approvals(client, alex)
    assert fresh["id"] != item["id"]
    assert sorted(d for _, _, d in steps(test_env, sheet["id"])) == ["pending", "pending", "returned", "superseded"]
    assert len(notes(client, alex, "timesheets.submitted")) == 2  # one per submission
    assert "timesheet.returned" in audit_events(test_env, "timesheet.")


def test_tc24_approver_sees_hours_notes_and_labels_but_no_titles(maya):
    client, maya_hdrs, ids = maya
    sheet = open_week(client, maya_hdrs)
    jira = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "jira")
    assert client.patch(f"/api/timesheets/lines/{jira['id']}", headers=maya_hdrs, json={"hours": 3.25}).status_code == 200
    resp = client.post(f"/api/timesheets/{sheet['id']}/lines", headers=maya_hdrs, json={
        "project_id": ids["TECH-NOVA"], "type": "knowledge transfer", "day": WED.isoformat(), "hours": 2,
        "note": "Handover from Daniel"})
    assert resp.status_code == 201, resp.text
    submit(client, maya_hdrs, sheet)

    resp = client.get("/api/timesheets/approvals", headers=login(client, ALEX))
    (item,) = resp.json()
    keys = set()

    def walk(obj):
        if isinstance(obj, dict):
            keys.update(obj)
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(resp.json())
    assert not keys & {"detail", "evidence_ids"}
    assert "private title" not in resp.text  # every seeded evidence row has detail="private title"
    lines = [ln for g in item["groups"] for ln in g["lines"]]
    assert {ln["source_label"] for ln in lines} == {"from activity", "edited (was 2.5h)", "manual"}
    assert any(ln["note"] == "Handover from Daniel" and ln["hours"] == 2.0 for ln in lines)


def test_internal_only_pm_own_and_sector_manager_sheets(test_env):
    client, SessionLocal = test_env
    db = SessionLocal()
    seed_demo_world(db)
    nova = db.query(Project).filter_by(code="TECH-NOVA").one()
    alex_id = db.query(User).filter_by(email=ALEX).one().id
    db.add(ProjectMembership(project_id=nova.id, user_id=alex_id, start_date=date(2026, 11, 1),
                             created_by_user_id=nova.created_by_user_id))
    db.commit()
    nova_id = nova.id
    db.close()
    sarah, elena = login(client, SARAH), login(client, "elena.vance@surge.global")

    # Internal-only: straight to the sector manager
    daniel = login(client, "daniel.okafor@surge.global")
    d_sheet = open_week(client, daniel)
    assert add_line(client, daniel, d_sheet, MON, 2, type_="admin").status_code == 201
    submit(client, daniel, d_sheet)
    # PM's own sheet: his Nova group goes to the sector manager too
    alex = login(client, ALEX)
    a_sheet = open_week(client, alex)
    assert add_line(client, alex, a_sheet, MON, 3, project_id=nova_id, type_="development").status_code == 201
    submit(client, alex, a_sheet)
    assert approvals(client, alex) == []

    items = {i["employee_name"]: i for i in approvals(client, sarah)}
    assert set(items) == {"Daniel Okafor", "Alex Rivera"}
    assert all(i["stage"] == "final" for i in items.values())
    assert [g["name"] for g in items["Alex Rivera"]["groups"]] == ["Nova"]
    assert decide(client, sarah, items["Daniel Okafor"]["id"]).json()["timesheet_status"] == "approved"
    (to_sarah,) = [n for n in notes(client, sarah, "timesheets.submitted") if n["ref_id"] == items["Alex Rivera"]["id"]]
    assert to_sarah["link"] == "approvals"

    # Sector manager's own sheet: Leadership
    s_sheet = open_week(client, sarah)
    assert add_line(client, sarah, s_sheet, MON, 1, type_="admin").status_code == 201
    submit(client, sarah, s_sheet)
    (lead_item,) = approvals(client, elena)
    assert (lead_item["employee_name"], lead_item["stage"]) == ("Sarah Chen", "final")

    # Only the assigned approver: 403 and an rbac.denied row
    denied = decide(client, daniel, lead_item["id"])
    assert denied.status_code == 403
    db = SessionLocal()
    rows = [r.metadata_json for r in db.query(SecurityAuditLog).filter_by(event_type="rbac.denied")]
    db.close()
    assert any(m.get("approval_id") == lead_item["id"] for m in rows)
    assert decide(client, daniel, "no-such-step").status_code == 404
    assert decide(client, elena, lead_item["id"]).json()["timesheet_status"] == "approved"


def test_tc25_each_event_notifies_the_right_person_once(test_env):
    client, SessionLocal = test_env
    db = SessionLocal()
    seed_demo_world(db)
    maya_id = db.query(User).filter_by(email=MAYA).one().id
    db.close()
    sarah, elena, alex = login(client, SARAH), login(client, "elena.vance@surge.global"), login(client, ALEX)
    it_hdrs, kevin = login(client, "it.manager@surge.global"), login(client, "kevin.rodrigo@surge.global")
    alex_id = _login(client, ALEX)["user"]["id"]

    # Project awaiting confirmation -> Leadership, once even when the event is replayed
    created = client.post("/api/projects", headers=sarah, json={
        "code": "tech-vega", "name": "Vega", "client_name": "Vega Systems (fictional)",
        "description": "Telemetry pipeline.", "project_manager_id": alex_id, "start_date": "2027-01-10",
        "end_date": "2027-04-30", "justification": "Fictional test project."})
    assert created.status_code == 201, created.text
    project = created.json()
    db = SessionLocal()
    replay = DomainEvent(name="projects.creation_requested", db=db, payload={
        "project_id": project["id"], "code": project["code"], "department_code": "technology",
        "project_manager_id": alex_id})
    event_bus.publish(replay)
    event_bus.publish(replay)
    db.close()
    (to_elena,) = notes(client, elena, "projects.creation_requested")
    assert (to_elena["link"], to_elena["ref_id"]) == ("projects", project["id"])
    assert "TECH-VEGA" in to_elena["message"]
    assert client.get(f"/api/projects/{project['id']}", headers=elena).status_code == 200  # the link opens
    assert notes(client, sarah, "projects.creation_requested") == []

    # Access requested -> every IT user; decided -> the requesting PM
    nova = next(p for p in client.get("/api/projects", headers=alex).json() if p["code"] == "TECH-NOVA")
    staging = next(r for r in client.get(f"/api/projects/{nova['id']}/resources", headers=alex).json()
                   if r["ref"] == "nova-staging")
    req = client.post(f"/api/projects/{nova['id']}/access-requests", headers=alex,
                      json={"resource_id": staging["id"], "target_user_id": maya_id, "reason": "Testing"})
    assert req.status_code == 201, req.text
    for headers in (it_hdrs, kevin):
        (n,) = notes(client, headers, "projects.access_requested")
        assert (n["link"], n["ref_id"]) == ("access_requests", req.json()["id"])
        assert client.get("/api/access-requests", headers=headers).status_code == 200  # the link opens
    review = client.post(f"/api/access-requests/{req.json()['id']}/review", headers=it_hdrs,
                         json={"decision": "approve"})
    assert review.status_code == 200, review.text
    (to_alex,) = notes(client, alex, "projects.access_granted")
    assert to_alex["link"] == "projects" and "TECH-NOVA" in to_alex["message"]
    assert notes(client, login(client, MAYA), "projects.access_granted") == []

    # Read: own only
    read = client.post(f"/api/notifications/{to_alex['id']}/read", headers=alex)
    assert read.status_code == 200 and read.json()["read_at"]
    assert client.post(f"/api/notifications/{to_alex['id']}/read", headers=sarah).status_code == 404

    # Subscribers stay registered once although create_app() runs for every test
    create_app()
    for name, handler in _SUBSCRIBERS.items():
        assert event_bus._handlers[name].count(handler) == 1, name


def test_return_at_the_final_stage_then_resubmit_notifies_the_new_final_step(test_env, maya):
    client, maya_hdrs, _ = maya
    sheet = open_week(client, maya_hdrs)
    submit(client, maya_hdrs, sheet)
    alex, sarah = login(client, ALEX), login(client, SARAH)
    (item,) = approvals(client, alex)
    assert decide(client, alex, item["id"]).status_code == 200
    (final,) = approvals(client, sarah)
    assert decide(client, sarah, final["id"], "return", reason="Wednesday is missing.").status_code == 200

    submit(client, maya_hdrs, open_week(client, maya_hdrs))
    (item,) = approvals(client, alex)
    assert decide(client, alex, item["id"]).json()["timesheet_status"] == "pm_approved"
    (new_final_id,) = [sid for sid, project_id, d in steps(test_env, sheet["id"]) if project_id is None and d == "pending"]
    assert new_final_id != final["id"]
    assert {n["ref_id"] for n in notes(client, sarah, "timesheets.pm_approved")} == {final["id"], new_final_id}


def test_a_failing_subscriber_does_not_fail_the_publisher(maya):
    client, maya_hdrs, _ = maya

    def broken(_event):
        raise RuntimeError("subscriber bug")

    event_bus.subscribe("timesheets.submitted", broken)
    try:
        submit(client, maya_hdrs, open_week(client, maya_hdrs))  # asserts 200
    finally:
        event_bus.unsubscribe("timesheets.submitted", broken)
    assert len(notes(client, login(client, ALEX), "timesheets.submitted")) == 1  # earlier subscribers still ran


def test_pm_reassignment_moves_pending_project_steps(test_env, maya):
    client, maya_hdrs, ids = maya
    db = test_env[1]()
    daniel_user = db.query(User).filter_by(email="daniel.okafor@surge.global").one()
    daniel_user.role = "project_manager"
    daniel_id = daniel_user.id
    db.commit()
    db.close()
    submit(client, maya_hdrs, open_week(client, maya_hdrs))
    alex, daniel = login(client, ALEX), login(client, "daniel.okafor@surge.global")
    (item,) = approvals(client, alex)

    resp = client.patch(f"/api/projects/{ids['TECH-NOVA']}/pm", headers=login(client, SARAH),
                        json={"project_manager_id": daniel_id, "reason": "Alex moves to Orbit full time."})
    assert resp.status_code == 200, resp.text
    assert approvals(client, alex) == []
    assert decide(client, alex, item["id"]).status_code == 403
    (moved,) = approvals(client, daniel)
    assert (moved["id"], moved["stage"]) == (item["id"], "project")
    assert decide(client, daniel, item["id"]).json()["timesheet_status"] == "pm_approved"

    create_app()
    assert event_bus._handlers["projects.pm_reassigned"].count(_on_pm_reassigned) == 1


def test_new_pm_never_approves_their_own_hours(test_env, maya):
    client, maya_hdrs, ids = maya
    sheet = submit(client, maya_hdrs, open_week(client, maya_hdrs))
    db = test_env[1]()
    maya_id = db.query(User).filter_by(email=MAYA).one().id
    event_bus.publish(DomainEvent(name="projects.pm_reassigned", db=db, payload={
        "project_id": ids["TECH-NOVA"], "new_pm_id": maya_id,
        "old_pm_id": db.query(User).filter_by(email=ALEX).one().id}))
    db.close()
    assert approvals(client, maya_hdrs) == []
    (final,) = approvals(client, login(client, SARAH))  # nothing is left waiting for a PM
    assert (final["timesheet_id"], final["stage"]) == (sheet["id"], "final")
    assert len(notes(client, login(client, SARAH), "timesheets.pm_approved")) == 1


def test_final_approver_leaving_moves_the_step_to_leadership(test_env, maya):
    client, maya_hdrs, _ = maya
    sheet = submit(client, maya_hdrs, open_week(client, maya_hdrs))
    alex, elena = login(client, ALEX), login(client, "elena.vance@surge.global")
    (item,) = approvals(client, alex)
    assert decide(client, alex, item["id"]).status_code == 200

    hr, it = login(client, "hr.manager@surge.global"), login(client, "it.manager@surge.global")
    db = test_env[1]()
    sarah_id = db.query(User).filter_by(email=SARAH).one().id
    db.close()
    req = client.post("/api/account-requests/lifecycle", headers=hr, json={
        "target_user_id": sarah_id, "request_type": "deactivation", "reason": "Left the company"})
    assert req.status_code in (200, 201), req.text
    done = client.post(f"/api/account-requests/{req.json()['id']}/review", headers=it, json={"decision": "approve"})
    assert done.status_code == 200, done.text

    (final,) = approvals(client, elena)
    assert final["timesheet_id"] == sheet["id"]
    assert len(notes(client, elena, "timesheets.pm_approved")) == 1
    assert decide(client, elena, final["id"]).json()["timesheet_status"] == "approved"


def test_leadership_own_sheet_has_no_approver(test_env):
    client, _ = test_env
    elena = login(client, "elena.vance@surge.global")
    resp = client.post(f"/api/timesheets/{open_week(client, elena)['id']}/submit", headers=elena,
                       json={"acknowledge_under_cap": True})
    assert resp.status_code == 409 and "no manager" in resp.json()["detail"]
