"""Sign-in and security history checks, taken from the Sprint 1 acceptance tests (pull request #1)."""

import json

from app.seed import DEFAULT_DEMO_PASSWORD
from conftest import _auth, _login

MAYA, KEVIN = "maya.fernando@surge.global", "kevin.rodrigo@surge.global"
TEMP_PASSWORD, WRONG_PASSWORD = "SurgeValid#2026", "WrongPassword1!"


def _logs(client, headers):
    resp = client.get("/api/security/audit-logs?limit=250", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_us01_wrong_password_and_unknown_email_look_the_same(test_env):
    client, _ = test_env
    wrong, unknown = (
        client.post("/api/auth/login", json={"email": email, "password": WRONG_PASSWORD})
        for email in (MAYA, "nobody@surge.global")
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "set-cookie" not in wrong.headers


def test_us23_history_holds_no_passwords_or_tokens(test_env):
    client, _ = test_env
    session = _login(client, KEVIN)
    kevin = _auth(session["access_token"])
    request = next(
        r for r in client.get("/api/account-requests", headers=kevin).json()
        if r["payload_json"]["email"] == "zara.menon@surge.global"
    )
    client.post(
        f"/api/account-requests/{request['id']}/review", headers=kevin,
        json={"decision": "approve", "initial_password": TEMP_PASSWORD},
    ).raise_for_status()
    client.post("/api/auth/login", json={"email": MAYA, "password": WRONG_PASSWORD})

    logs = _logs(client, kevin)
    assert {"user.created", "auth.login_failed"} <= {log["event_type"] for log in logs}
    history = json.dumps(logs)
    for secret in (TEMP_PASSWORD, DEFAULT_DEMO_PASSWORD, WRONG_PASSWORD, session["access_token"]):
        assert secret not in history


def test_us23_history_cannot_be_changed_or_deleted(test_env):
    client, _ = test_env
    kevin = _auth(_login(client, KEVIN)["access_token"])
    entry = _logs(client, kevin)[0]
    url = f"/api/security/audit-logs/{entry['id']}"
    for method in ("DELETE", "PATCH", "PUT"):
        assert client.request(method, url, headers=kevin, json={"detail": "edited"}).status_code in (404, 405)
    assert entry in _logs(client, kevin)
