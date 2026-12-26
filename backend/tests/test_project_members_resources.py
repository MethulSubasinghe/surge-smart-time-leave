from datetime import timedelta

from conftest import _auth, _login

from app.core.dates import business_today
from app.modules.projects.contracts import projects_contract


def _project_by_code(client, headers, code: str) -> dict:
    resp = client.get("/api/projects", headers=headers)
    assert resp.status_code == 200, resp.text
    return next(p for p in resp.json() if p["code"] == code)


def _create_tech_vega(client, tech_hdrs, alex_id: str) -> dict:
    resp = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={
            "code": "TECH-VEGA",
            "name": "Vega Telemetry Engine",
            "project_manager_id": alex_id,
            "justification": "Signed SOW for Q1 engineering delivery.",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_members_lifecycle_tc07_tc08_and_removal(test_env):
    client, SessionLocal = test_env
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    alex = _login(client, "alex.rivera@surge.global")
    maya = _login(client, "maya.fernando@surge.global")
    daniel = _login(client, "daniel.okafor@surge.global")
    liam = _login(client, "liam.perera@surge.global")
    maya_id, daniel_id = maya["user"]["id"], daniel["user"]["id"]

    vega = _create_tech_vega(client, tech_hdrs, alex["user"]["id"])
    members_url = f"/api/projects/{vega['id']}/members"

    # TC-07: pending_approval project cannot take members
    pending = client.post(members_url, headers=tech_hdrs, json={"user_id": maya_id})
    assert pending.status_code == 409, pending.text

    approve = client.post(
        f"/api/projects/{vega['id']}/review", headers=lead_hdrs, json={"decision": "approve"}
    )
    assert approve.status_code == 200, approve.text

    # TC-08: Maya and Daniel become members from today
    for uid in (maya_id, daniel_id):
        resp = client.post(members_url, headers=tech_hdrs, json={"user_id": uid})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["status"] == "active"
        assert body["start_date"] == business_today().isoformat()
        assert body["end_date"] is None

    # Duplicate active membership
    dup = client.post(members_url, headers=tech_hdrs, json={"user_id": maya_id})
    assert dup.status_code == 409

    # Employee from another sector cannot be added
    wrong_sector = client.post(members_url, headers=tech_hdrs, json={"user_id": liam["user"]["id"]})
    assert wrong_sector.status_code == 400

    # Read access: members and PM can view, outsiders cannot
    assert client.get(members_url, headers=_auth(daniel["access_token"])).status_code == 200
    assert client.get(members_url, headers=_auth(alex["access_token"])).status_code == 200
    assert client.get(members_url, headers=_auth(liam["access_token"])).status_code == 403

    listed = client.get(members_url, headers=tech_hdrs).json()
    maya_membership = next(m for m in listed if m["user_id"] == maya_id)

    # Remove Maya: row kept, end_date today, status ended
    removed = client.delete(f"{members_url}/{maya_membership['id']}", headers=tech_hdrs)
    assert removed.status_code == 200, removed.text
    assert removed.json()["status"] == "ended"
    assert removed.json()["end_date"] == business_today().isoformat()
    assert len(client.get(members_url, headers=tech_hdrs).json()) == 2

    # end_date is inclusive: still a member today, not tomorrow
    db = SessionLocal()
    try:
        today = business_today()
        assert projects_contract.is_member(db, user_id=maya_id, project_id=vega["id"], on_date=today)
        assert not projects_contract.is_member(
            db, user_id=maya_id, project_id=vega["id"], on_date=today + timedelta(days=1)
        )
        assert not projects_contract.is_member(
            db, user_id=maya_id, project_id=vega["id"], on_date=today - timedelta(days=1)
        )
        assert [m.project_id for m in projects_contract.list_active_memberships(
            db, user_id=daniel_id, on_date=today + timedelta(days=30)
        )] == [vega["id"]]
    finally:
        db.close()

    # Removing an already-ended membership conflicts
    again = client.delete(f"{members_url}/{maya_membership['id']}", headers=tech_hdrs)
    assert again.status_code == 409

    # Same-day re-add: the ended membership still covers today, so it is reopened and there is no second row
    readd = client.post(members_url, headers=tech_hdrs, json={"user_id": maya_id})
    assert readd.status_code == 201, readd.text
    assert (readd.json()["id"], readd.json()["end_date"]) == (maya_membership["id"], None)
    assert len(client.get(members_url, headers=tech_hdrs).json()) == 2
    db = SessionLocal()
    try:
        rows = projects_contract.list_active_memberships(db, user_id=maya_id, on_date=business_today())
        assert [m.project_id for m in rows].count(vega["id"]) == 1
    finally:
        db.close()


def test_non_sector_manager_cannot_add_member_and_is_audited(test_env):
    client, _ = test_env
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    design_hdrs = _auth(_login(client, "design.manager@surge.global")["access_token"])
    maya_id = _login(client, "maya.fernando@surge.global")["user"]["id"]
    nova = _project_by_code(client, lead_hdrs, "TECH-NOVA")
    url = f"/api/projects/{nova['id']}/members"

    # PM (not a sector manager) and another sector's manager are both refused
    assert client.post(url, headers=alex_hdrs, json={"user_id": maya_id}).status_code == 403
    assert client.post(url, headers=design_hdrs, json={"user_id": maya_id}).status_code == 403

    logs = client.get("/api/security/audit-logs?event_type=rbac.denied", headers=lead_hdrs)
    assert logs.status_code == 200
    assert any(
        l["metadata_json"].get("project_id") == nova["id"]
        and l["actor_email"] == "alex.rivera@surge.global"
        for l in logs.json()
    )


def test_resources_rbac_duplicates_and_lookup(test_env):
    client, SessionLocal = test_env
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    alex = _login(client, "alex.rivera@surge.global")
    alex_hdrs = _auth(alex["access_token"])
    nina_hdrs = _auth(_login(client, "nina.kaur@surge.global")["access_token"])

    nova = _project_by_code(client, lead_hdrs, "TECH-NOVA")
    nova_url = f"/api/projects/{nova['id']}/resources"

    # PM of another project (Nina, DES-AURORA) cannot register on TECH-NOVA
    other_pm = client.post(nova_url, headers=nina_hdrs, json={"kind": "jira_project", "ref": "nova"})
    assert other_pm.status_code == 403

    # Pending project: even its own PM cannot register
    vega = _create_tech_vega(client, tech_hdrs, alex["user"]["id"])
    vega_url = f"/api/projects/{vega['id']}/resources"
    assert client.post(
        vega_url, headers=alex_hdrs, json={"kind": "github_repo", "ref": "surge/nova-api"}
    ).status_code == 409
    client.post(f"/api/projects/{vega['id']}/review", headers=lead_hdrs, json={"decision": "approve"})

    # TC-10: Jira key normalised, "NOVA" duplicates "nova"
    first = client.post(nova_url, headers=alex_hdrs, json={"kind": "jira_project", "ref": " nova "})
    assert first.status_code == 201, first.text
    assert first.json()["ref"] == "NOVA"
    dup = client.post(nova_url, headers=alex_hdrs, json={"kind": "jira_project", "ref": "NOVA"})
    assert dup.status_code == 409

    # Malformed repo and unknown kind are rejected
    assert client.post(
        nova_url, headers=alex_hdrs, json={"kind": "github_repo", "ref": "not-a-repo"}
    ).status_code == 400
    assert client.post(nova_url, headers=alex_hdrs, json={"kind": "ftp", "ref": "x"}).status_code == 422

    # Same repo on two projects; lookup is case-insensitive and returns both
    repo_nova = client.post(
        nova_url, headers=alex_hdrs, json={"kind": "github_repo", "ref": "Surge/Nova-API"}
    )
    assert repo_nova.status_code == 201
    assert repo_nova.json()["ref"] == "surge/nova-api"
    assert client.post(
        vega_url, headers=alex_hdrs, json={"kind": "github_repo", "ref": "surge/nova-api"}
    ).status_code == 201

    db = SessionLocal()
    try:
        found = projects_contract.find_projects_for_resource(
            db, kind="github_repo", ref="SURGE/nova-api"
        )
        assert {p.code for p in found} == {"TECH-NOVA", "TECH-VEGA"}
    finally:
        db.close()

    # Retire on Nova: lookup now only returns Vega; Nina cannot retire
    rid = repo_nova.json()["id"]
    assert client.post(f"{nova_url}/{rid}/retire", headers=nina_hdrs).status_code == 403
    retired = client.post(f"{nova_url}/{rid}/retire", headers=alex_hdrs)
    assert retired.status_code == 200
    assert retired.json()["status"] == "retired"
    db = SessionLocal()
    try:
        found = projects_contract.find_projects_for_resource(
            db, kind="github_repo", ref="surge/nova-api"
        )
        assert [p.code for p in found] == ["TECH-VEGA"]
    finally:
        db.close()

    # Registering a retired ref again reactivates the same row
    again = client.post(nova_url, headers=alex_hdrs, json={"kind": "github_repo", "ref": "surge/nova-api"})
    assert again.status_code == 201, again.text
    assert again.json()["id"] == rid
    assert again.json()["status"] == "active"

    listed = client.get(nova_url, headers=tech_hdrs)
    assert listed.status_code == 200
    assert {r["ref"] for r in listed.json()} == {"NOVA", "surge/nova-api"}

    events = client.get(
        "/api/security/audit-logs?event_type=project.resource_registered", headers=lead_hdrs
    ).json()
    assert len(events) == 4


def test_my_projects_lists_memberships_covering_the_date(test_env):
    client, _ = test_env
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    alex = _login(client, "alex.rivera@surge.global")
    daniel = _login(client, "daniel.okafor@surge.global")
    daniel_hdrs = _auth(daniel["access_token"])

    vega = _create_tech_vega(client, tech_hdrs, alex["user"]["id"])
    client.post(f"/api/projects/{vega['id']}/review", headers=lead_hdrs, json={"decision": "approve"})

    # Not a member yet: empty list (also proves "mine" is not captured as a project id)
    before = client.get("/api/projects/mine", headers=daniel_hdrs)
    assert before.status_code == 200, before.text
    assert before.json() == []

    added = client.post(
        f"/api/projects/{vega['id']}/members", headers=tech_hdrs, json={"user_id": daniel["user"]["id"]}
    )
    assert added.status_code == 201, added.text

    today = business_today()
    mine = client.get("/api/projects/mine", headers=daniel_hdrs).json()
    assert mine == [{"id": vega["id"], "code": "TECH-VEGA", "name": "Vega Telemetry Engine"}]
    explicit = client.get(f"/api/projects/mine?on_date={today.isoformat()}", headers=daniel_hdrs)
    assert explicit.json() == mine

    # Membership starts today: yesterday is outside it
    yesterday = (today - timedelta(days=1)).isoformat()
    assert client.get(f"/api/projects/mine?on_date={yesterday}", headers=daniel_hdrs).json() == []

    # Other employees do not see it
    liam_hdrs = _auth(_login(client, "liam.perera@surge.global")["access_token"])
    assert vega["id"] not in [p["id"] for p in client.get("/api/projects/mine", headers=liam_hdrs).json()]

    assert client.get("/api/projects/mine").status_code == 401
