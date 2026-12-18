import json

from conftest import _auth, _login

from app.seed import DEFAULT_DEMO_PASSWORD

TEMP_PASSWORD = "SurgeValid#2026"


def _logs(client, hdrs, query=""):
    resp = client.get(f"/api/security/audit-logs?limit=250{query}", headers=hdrs)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_us23_01_decisions_record_who_when_what_and_which_record(test_env):
    client, _ = test_env
    kevin = _auth(_login(client, "kevin.rodrigo@surge.global")["access_token"])
    elena = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    zara_req = next(r for r in client.get("/api/account-requests", headers=kevin).json() if r["payload_json"]["email"] == "zara.menon@surge.global")
    aurora = next(p for p in client.get("/api/projects", headers=elena).json() if p["code"] == "DES-AURORA")

    client.post(f"/api/account-requests/{zara_req['id']}/review", headers=kevin, json={"decision": "approve", "initial_password": TEMP_PASSWORD}).raise_for_status()
    client.post(f"/api/projects/{aurora['id']}/review", headers=elena, json={"decision": "approve"}).raise_for_status()

    created = next(log for log in _logs(client, elena, "&event_type=user.created") if log["metadata_json"].get("request_id") == zara_req["id"])
    approved = next(log for log in _logs(client, elena, "&event_type=project.approved") if log["metadata_json"].get("project_id") == aurora["id"])
    assert created["actor_email"] == "kevin.rodrigo@surge.global" and created["created_at"] and created["target_user_id"]
    assert approved["actor_email"] == "elena.vance@surge.global" and approved["created_at"]


def test_us23_02_refusals_record_person_and_record(test_env):
    client, _ = test_env
    alex = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    amara = _auth(_login(client, "amara.sen@surge.global")["access_token"])
    elena = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    daniel_id = _login(client, "daniel.okafor@surge.global")["user"]["id"]
    atlas = next(p for p in client.get("/api/projects", headers=elena).json() if p["code"] == "TECH-ATLAS")

    assert client.post(f"/api/projects/{atlas['id']}/members", headers=alex, json={"user_id": daniel_id}).status_code == 403
    assert client.post("/api/projects/resource-requests/req-123/review", headers=amara, json={"decision": "grant"}).status_code == 403

    denied = _logs(client, elena, "&event_type=rbac.denied")
    assert any(l["actor_email"] == "alex.rivera@surge.global" and l["metadata_json"].get("project_id") == atlas["id"] for l in denied)
    assert any(l["actor_email"] == "amara.sen@surge.global" and l["metadata_json"].get("request_id") == "req-123" for l in denied)


def test_us23_03_no_passwords_tokens_or_secrets_in_history(test_env):
    client, _ = test_env
    kevin_session = _login(client, "kevin.rodrigo@surge.global")
    kevin = _auth(kevin_session["access_token"])
    jira_token = "jira-secret-token-9876"
    client.put(
        "/api/integrations/org/jira",
        headers=kevin,
        json={"base_url": "https://surgeglobal.atlassian.net", "account_email": "it@surge.global", "api_token": jira_token},
    ).raise_for_status()
    zara_req = next(r for r in client.get("/api/account-requests", headers=kevin).json() if r["payload_json"]["email"] == "zara.menon@surge.global")
    client.post(f"/api/account-requests/{zara_req['id']}/review", headers=kevin, json={"decision": "approve", "initial_password": TEMP_PASSWORD}).raise_for_status()
    client.post("/api/auth/login", json={"email": "maya.fernando@surge.global", "password": "WrongPassword1!"})

    history = json.dumps(_logs(client, kevin))
    for secret in (jira_token, TEMP_PASSWORD, DEFAULT_DEMO_PASSWORD, "WrongPassword1!", kevin_session["access_token"], kevin_session["refresh_token"]):
        assert secret not in history


def test_us23_04_history_cannot_be_edited_or_deleted(test_env):
    client, _ = test_env
    kevin = _auth(_login(client, "kevin.rodrigo@surge.global")["access_token"])
    entry = _logs(client, kevin)[0]
    url = f"/api/security/audit-logs/{entry['id']}"

    assert client.delete(url, headers=kevin).status_code in (404, 405)
    assert client.patch(url, headers=kevin, json={"detail": "edited"}).status_code in (404, 405)
    assert client.put(url, headers=kevin, json={"detail": "edited"}).status_code in (404, 405)
    assert any(log["id"] == entry["id"] and log["detail"] == entry["detail"] for log in _logs(client, kevin))
