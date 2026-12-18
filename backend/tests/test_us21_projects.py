from datetime import datetime, timezone

from conftest import _auth, _login

from app.modules.projects.models import ProjectMember


def _setup(client):
    """Logs in the cast and creates the pending project VEGA (Sarah, PM Alex)."""
    users = {
        name: _login(client, f"{email}@surge.global")
        for name, email in {
            "sarah": "tech.manager",
            "elena": "elena.vance",
            "alex": "alex.rivera",
            "maya": "maya.fernando",
            "daniel": "daniel.okafor",
            "liam": "liam.perera",
        }.items()
    }
    hdrs = {name: _auth(u["access_token"]) for name, u in users.items()}
    ids = {name: u["user"]["id"] for name, u in users.items()}
    vega = client.post(
        "/api/projects",
        headers=hdrs["sarah"],
        json={"code": "VEGA", "name": "Vega Platform", "project_manager_id": ids["alex"], "justification": "Signed SOW"},
    )
    assert vega.status_code == 201, vega.text
    return hdrs, ids, vega.json()


def _confirm(client, hdrs, project):
    resp = client.post(f"/api/projects/{project['id']}/review", headers=hdrs["elena"], json={"decision": "approve"})
    assert resp.status_code == 200, resp.text


def _add(client, hdrs, project, user_id, actor="sarah"):
    return client.post(f"/api/projects/{project['id']}/members", headers=hdrs[actor], json={"user_id": user_id})


def test_us21_01_create_project_awaits_confirmation_in_own_sector(test_env):
    client, _ = test_env
    _, ids, vega = _setup(client)

    assert vega["status"] == "pending_approval"
    assert vega["department_code"] == "technology"
    assert vega["project_manager_id"] == ids["alex"]


def test_us21_02_project_in_other_sector_is_refused(test_env):
    client, _ = test_env
    hdrs, _, _ = _setup(client)
    nina_id = _login(client, "nina.kaur@surge.global")["user"]["id"]

    resp = client.post(
        "/api/projects",
        headers=hdrs["sarah"],
        json={"code": "DES-X", "name": "Design Side Project", "project_manager_id": nina_id, "justification": "Cross-sector"},
    )
    assert resp.status_code == 403


def test_us21_03_no_staffing_before_confirmation(test_env):
    client, _ = test_env
    hdrs, ids, vega = _setup(client)

    assert _add(client, hdrs, vega, ids["maya"]).status_code == 400
    access = client.post(
        f"/api/projects/{vega['id']}/resource-requests",
        headers=hdrs["alex"],
        json={"target_user_id": ids["alex"], "provider": "jira", "resource_identifier": "VEGA", "justification": "Board"},
    )
    assert access.status_code == 400
    assert "active" in access.json()["detail"].lower()


def test_us21_04_leadership_confirms_and_memberships_start_today(test_env):
    client, _ = test_env
    hdrs, ids, vega = _setup(client)
    _confirm(client, hdrs, vega)

    assert client.get(f"/api/projects/{vega['id']}", headers=hdrs["sarah"]).json()["status"] == "active"
    today = datetime.now(timezone.utc).date().isoformat()
    for person in ("maya", "daniel"):
        member = _add(client, hdrs, vega, ids[person])
        assert member.status_code == 201, member.text
        assert member.json()["assigned_at"][:10] == today


def test_us21_05_leadership_rejects_only_with_reason(test_env):
    client, _ = test_env
    hdrs, _, vega = _setup(client)
    url = f"/api/projects/{vega['id']}/review"

    assert client.post(url, headers=hdrs["elena"], json={"decision": "reject"}).status_code == 400
    assert client.post(url, headers=hdrs["elena"], json={"decision": "reject", "review_note": "No budget in Q1"}).status_code == 200

    seen_by_sarah = client.get(f"/api/projects/{vega['id']}", headers=hdrs["sarah"]).json()
    assert seen_by_sarah["status"] == "rejected"
    assert seen_by_sarah["review_note"] == "No budget in Q1"


def test_us21_06_member_from_another_sector_is_refused(test_env):
    client, _ = test_env
    hdrs, ids, vega = _setup(client)
    _confirm(client, hdrs, vega)

    assert _add(client, hdrs, vega, ids["liam"]).status_code == 403


def test_us21_07_duplicate_member_is_refused(test_env):
    client, _ = test_env
    hdrs, ids, vega = _setup(client)
    _confirm(client, hdrs, vega)

    assert _add(client, hdrs, vega, ids["maya"]).status_code == 201
    assert _add(client, hdrs, vega, ids["maya"]).status_code == 409
    members = client.get(f"/api/projects/{vega['id']}/members", headers=hdrs["sarah"]).json()
    assert [m["user_id"] for m in members].count(ids["maya"]) == 1


def test_us21_08_removed_member_keeps_history_with_end_time(test_env):
    client, SessionFactory = test_env
    hdrs, ids, vega = _setup(client)
    _confirm(client, hdrs, vega)
    member_id = _add(client, hdrs, vega, ids["daniel"]).json()["id"]

    assert client.delete(f"/api/projects/{vega['id']}/members/{member_id}", headers=hdrs["sarah"]).status_code == 200

    current = client.get(f"/api/projects/{vega['id']}/members", headers=hdrs["sarah"]).json()
    assert all(m["user_id"] != ids["daniel"] for m in current)
    db = SessionFactory()
    try:
        row = db.get(ProjectMember, member_id)
        assert row is not None and row.is_active is False and row.removed_at is not None
    finally:
        db.close()


def test_us21_09_only_sector_manager_staffs_and_refusals_are_recorded(test_env):
    client, _ = test_env
    hdrs, ids, vega = _setup(client)
    _confirm(client, hdrs, vega)
    member_id = _add(client, hdrs, vega, ids["maya"]).json()["id"]

    for actor in ("alex", "maya"):
        assert _add(client, hdrs, vega, ids["daniel"], actor=actor).status_code == 403
        assert client.delete(f"/api/projects/{vega['id']}/members/{member_id}", headers=hdrs[actor]).status_code == 403

    denied = client.get("/api/security/audit-logs?event_type=rbac.denied", headers=hdrs["elena"]).json()
    for email in ("alex.rivera@surge.global", "maya.fernando@surge.global"):
        assert any(log["actor_email"] == email and log["metadata_json"].get("project_id") == vega["id"] for log in denied)
