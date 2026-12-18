from conftest import _auth, _login

from app.core.security import create_access_token
from app.seed import DEFAULT_DEMO_PASSWORD

MAYA = "maya.fernando@surge.global"


def test_us01_01_sign_in_shows_only_employee_functions(test_env):
    client, _ = test_env
    maya = _login(client, MAYA)

    assert maya["user"]["role"] == "employee"
    assert not any(maya["user"]["capabilities"].values())


def test_us01_02_wrong_password_creates_no_session_and_hides_which_part_failed(test_env):
    client, _ = test_env
    wrong_pw = client.post("/api/auth/login", json={"email": MAYA, "password": "WrongPassword1!"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@surge.global", "password": "WrongPassword1!"})

    assert wrong_pw.status_code == 401
    assert "access_token" not in wrong_pw.json()
    assert "set-cookie" not in wrong_pw.headers
    assert wrong_pw.json()["detail"] == unknown.json()["detail"]


def test_us01_03_lockout_refuses_even_correct_password(test_env):
    client, _ = test_env
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": MAYA, "password": "WrongPassword1!"}).status_code == 401

    locked = client.post("/api/auth/login", json={"email": MAYA, "password": DEFAULT_DEMO_PASSWORD})
    assert locked.status_code == 423


def test_us01_04_employee_sees_only_own_records(test_env):
    client, _ = test_env
    it_hdrs = _auth(_login(client, "it.manager@surge.global")["access_token"])
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    daniel_id = _login(client, "daniel.okafor@surge.global")["user"]["id"]
    maya_hdrs = _auth(_login(client, MAYA)["access_token"])

    client.put(
        "/api/integrations/org/jira",
        headers=it_hdrs,
        json={"base_url": "https://surgeglobal.atlassian.net", "account_email": "it@surge.global", "api_token": "tok-1234"},
    ).raise_for_status()
    atlas = next(p for p in client.get("/api/projects", headers=lead_hdrs).json() if p["code"] == "TECH-ATLAS")
    client.post(
        f"/api/projects/{atlas['id']}/resource-requests",
        headers=alex_hdrs,
        json={"target_user_id": daniel_id, "provider": "jira", "resource_identifier": "ATLAS", "justification": "Board access"},
    ).raise_for_status()

    assert client.get("/api/users", headers=maya_hdrs).status_code == 403
    maya_reqs = client.get("/api/projects/resource-requests", headers=maya_hdrs)
    assert maya_reqs.status_code == 200
    assert all(r["target_user_id"] != daniel_id for r in maya_reqs.json())


def test_us01_05_capabilities_are_limited_by_role(test_env):
    client, _ = test_env
    maya = _login(client, MAYA)["user"]["capabilities"]
    kevin = _login(client, "kevin.rodrigo@surge.global")["user"]["capabilities"]
    elena = _login(client, "elena.vance@surge.global")["user"]["capabilities"]

    assert not maya["can_manage_users"] and not maya["can_review_account_requests"]
    assert kevin["can_review_account_requests"] and kevin["can_manage_integrations"]
    assert not kevin["can_approve_projects"]
    assert elena["can_approve_projects"] and not elena["can_manage_users"]

    maya_hdrs = _auth(_login(client, MAYA)["access_token"])
    assert client.get("/api/account-requests", headers=maya_hdrs).status_code == 403
    assert client.get("/api/integrations/org", headers=maya_hdrs).status_code == 403


def test_us01_06_sign_out_invalidates_the_refresh_session(test_env):
    client, _ = test_env
    maya = _login(client, MAYA)

    assert client.post("/api/auth/logout", json={"refresh_token": maya["refresh_token"]}).status_code == 200
    assert client.post("/api/auth/refresh", json={"refresh_token": maya["refresh_token"]}).status_code == 401


def test_us01_07_expired_access_token_is_refused_and_refresh_still_works(test_env):
    client, _ = test_env
    maya = _login(client, MAYA)
    expired, _ = create_access_token(maya["user"]["id"], expires_minutes=-1)

    me = client.get("/api/auth/me", headers=_auth(expired))
    assert me.status_code == 401
    assert "expired" in me.json()["detail"].lower()
    assert client.post("/api/auth/refresh", json={"refresh_token": maya["refresh_token"]}).status_code == 200
