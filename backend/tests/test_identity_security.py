import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.main import create_app
from app.seed import DEFAULT_DEMO_PASSWORD, seed_surge_organization


@pytest.fixture()
def test_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    seed_surge_organization(db)
    db.close()

    app = create_app()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, TestingSessionLocal


def _login(client: TestClient, email: str, password: str = DEFAULT_DEMO_PASSWORD) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health_and_security_headers(test_env):
    client, _ = test_env
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["architecture"] == "modular_monolith"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"


def test_fernet_token_encryption_roundtrip():
    secret = "ya29.test-google-oauth-token-12345"
    encrypted = encrypt_secret(secret)
    assert encrypted != secret
    assert decrypt_secret(encrypted) == secret


def test_surge_seven_departments_and_hierarchy_invariants(test_env):
    client, _ = test_env
    hr = _login(client, "hr.manager@surge.global")
    headers = _auth_header(hr["access_token"])

    depts = client.get("/api/departments", headers=headers)
    assert depts.status_code == 200
    dept_list = depts.json()
    assert len(dept_list) == 7

    by_code = {d["code"]: d for d in dept_list}
    assert {d["code"] for d in dept_list if d["kind"] == "sector"} == {
        "design",
        "marketing",
        "technology",
        "robotics",
    }
    assert {d["code"] for d in dept_list if d["kind"] == "internal"} == {
        "hr",
        "it",
        "leadership",
    }
    assert by_code["leadership"]["has_manager"] is False
    assert by_code["leadership"]["manager_id"] is None

    # Direct POST /api/users is blocked for BOTH HR and IT (dual-control required)
    it = _login(client, "it.manager@surge.global")
    it_headers = _auth_header(it["access_token"])
    for actor_headers in (headers, it_headers):
        direct_create = client.post(
            "/api/users",
            headers=actor_headers,
            json={
                "email": "bypass.attempt@surge.global",
                "full_name": "Bypass Attempt",
                "password": "SurgeValid#2026",
                "role": "employee",
                "department_code": "design",
                "job_title": "Designer",
            },
        )
        assert direct_create.status_code == 403

    # HR onboarding requests enforce Leadership & single-manager invariants up front
    bad_leadership_emp = client.post(
        "/api/account-requests/onboarding",
        headers=headers,
        json={
            "email": "invalid.lead@surge.global",
            "full_name": "Invalid Lead",
            "role": "employee",
            "department_code": "leadership",
            "job_title": "Assistant",
            "reason": "Testing invariant",
        },
    )
    assert bad_leadership_emp.status_code == 400

    # Non-leadership department rejects duplicate active manager
    dup_mgr = client.post(
        "/api/account-requests/onboarding",
        headers=headers,
        json={
            "email": "second.design.mgr@surge.global",
            "full_name": "Second Design Mgr",
            "role": "manager",
            "department_code": "design",
            "job_title": "Co-Manager",
            "reason": "Testing duplicate manager",
        },
    )
    assert dup_mgr.status_code == 409


def test_hr_to_it_dual_control_onboarding_and_contract_defaults(test_env):
    client, _ = test_env
    hr = _login(client, "hr.manager@surge.global")
    it = _login(client, "it.manager@surge.global")
    hr_headers = _auth_header(hr["access_token"])
    it_headers = _auth_header(it["access_token"])

    # IT CANNOT submit an onboarding request on its own
    it_onboard = client.post(
        "/api/account-requests/onboarding",
        headers=it_headers,
        json={
            "email": "shadow.it@surge.global",
            "full_name": "Shadow Account",
            "role": "employee",
            "department_code": "it",
            "job_title": "Admin",
            "reason": "IT trying to self-create",
        },
    )
    assert it_onboard.status_code == 403

    # HR submits part-time onboarding request without explicit hours -> defaults to 20h/wk
    pt_req_resp = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "parttime.mkt@surge.global",
            "full_name": "Tariq Fernando",
            "role": "employee",
            "department_code": "marketing",
            "job_title": "Content Specialist",
            "employment_type": "part_time",
            "reason": "Approved Marketing Q1 hire",
        },
    )
    assert pt_req_resp.status_code == 201, pt_req_resp.text
    pt_req = pt_req_resp.json()
    assert pt_req["status"] == "pending"
    assert pt_req["payload_json"]["weekly_capacity_hours"] == 20.0
    assert pt_req["payload_json"]["paid_leave_eligible"] is True

    # HR CANNOT approve its own onboarding request
    hr_self_approve = client.post(
        f"/api/account-requests/{pt_req['id']}/review",
        headers=hr_headers,
        json={"decision": "approve", "initial_password": "SurgeValid#2026"},
    )
    assert hr_self_approve.status_code == 403

    # IT approves & sets initial credentials -> account created strictly from HR details
    it_approve = client.post(
        f"/api/account-requests/{pt_req['id']}/review",
        headers=it_headers,
        json={
            "decision": "approve",
            "initial_password": "SurgeValid#2026",
            "review_note": "Provisioned SSO & email",
        },
    )
    assert it_approve.status_code == 200, it_approve.text
    approved = it_approve.json()
    assert approved["status"] == "approved"
    assert approved["target_user_id"] is not None

    # New employee can immediately sign in and is linked to Marketing Manager (Kavya Silva)
    tariq_login = _login(client, "parttime.mkt@surge.global", "SurgeValid#2026")
    assert tariq_login["user"]["weekly_capacity_hours"] == 20.0
    assert tariq_login["user"]["paid_leave_eligible"] is True
    assert tariq_login["user"]["manager_name"] == "Kavya Silva"

    # Consultant onboarding with custom 24h cap & fixed end date
    cons_req = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "consultant.tech@surge.global",
            "full_name": "Sora Takahashi",
            "role": "employee",
            "department_code": "technology",
            "job_title": "Cloud Advisor",
            "employment_type": "consultant",
            "weekly_capacity_hours": 24.0,
            "contract_start_date": "2027-01-04",
            "contract_end_date": "2027-06-30",
            "reason": "Cloud architecture consulting engagement",
        },
    )
    assert cons_req.status_code == 201
    cons_approve = client.post(
        f"/api/account-requests/{cons_req.json()['id']}/review",
        headers=it_headers,
        json={"decision": "approve", "initial_password": "SurgeValid#2026"},
    )
    assert cons_approve.status_code == 200
    sora = _login(client, "consultant.tech@surge.global", "SurgeValid#2026")["user"]
    assert sora["weekly_capacity_hours"] == 24.0
    assert sora["paid_leave_eligible"] is False
    assert sora["contract_end_date"] == "2027-06-30"


def _use_refresh_cookie(client, raw_token: str) -> None:
    # Same domain/path as the server's Set-Cookie, so this replaces the jar's cookie instead of adding a second one.
    client.cookies.set("surge_refresh_token", raw_token, domain="testserver.local", path="/api/auth")


def test_jwt_refresh_rotation_replay_detection_and_logout(test_env):
    client, _ = test_env
    session1 = _login(client, "alex.rivera@surge.global")
    assert "refresh_token" not in session1  # the refresh token lives only in the httpOnly cookie
    old_refresh = client.cookies["surge_refresh_token"]

    # Rotate refresh token (the cookie jar sends it; the response sets the new one)
    rotated = client.post("/api/auth/refresh")
    assert rotated.status_code == 200
    new_refresh = client.cookies["surge_refresh_token"]
    assert new_refresh != old_refresh

    # Replay the already-used old refresh token -> triggers family revocation!
    _use_refresh_cookie(client, old_refresh)
    replay = client.post("/api/auth/refresh")
    assert replay.status_code == 401
    assert "reuse" in replay.json()["detail"].lower()

    # The session1 access token belongs to the revoked family, so it is rejected too
    assert client.get("/api/auth/me", headers=_auth_header(session1["access_token"])).status_code == 401

    # The previously valid new_refresh from the same family must now ALSO be revoked!
    _use_refresh_cookie(client, new_refresh)
    compromised = client.post("/api/auth/refresh")
    assert compromised.status_code == 401

    # Verify audit log recorded auth.token_reuse_detected
    it_session = _login(client, "it.manager@surge.global")
    logs = client.get(
        "/api/security/audit-logs?event_type=auth.token_reuse_detected",
        headers=_auth_header(it_session["access_token"]),
    )
    assert logs.status_code == 200
    assert len(logs.json()) >= 1


def test_lockout_it_unlock_password_reset_and_deactivation_kills_sessions(test_env):
    client, _ = test_env
    target_email = "rohan.dias@surge.global"

    # 5 failed logins -> account locks
    for _ in range(5):
        bad = client.post("/api/auth/login", json={"email": target_email, "password": "WrongPassword1"})
        assert bad.status_code == 401

    locked = client.post("/api/auth/login", json={"email": target_email, "password": DEFAULT_DEMO_PASSWORD})
    assert locked.status_code == 423

    # HR cannot unlock accounts (IT-only security op)
    hr = _login(client, "hr.manager@surge.global")
    users = client.get("/api/users?search=rohan.dias", headers=_auth_header(hr["access_token"])).json()
    rohan_id = users[0]["id"]

    hr_unlock = client.patch(
        f"/api/users/{rohan_id}/status",
        headers=_auth_header(hr["access_token"]),
        json={"action": "unlock", "reason": "User called HR"},
    )
    assert hr_unlock.status_code == 403

    # IT CANNOT edit user profile/contract details (strictly HR-only)
    it = _login(client, "it.manager@surge.global")
    it_headers = _auth_header(it["access_token"])
    assert it["user"]["capabilities"]["can_edit_users"] is False
    assert hr["user"]["capabilities"]["can_edit_users"] is True

    it_edit = client.patch(
        f"/api/users/{rohan_id}",
        headers=it_headers,
        json={"job_title": "Unauthorized IT Edit"},
    )
    assert it_edit.status_code == 403

    # HR CAN edit user details
    hr_edit = client.patch(
        f"/api/users/{rohan_id}",
        headers=_auth_header(hr["access_token"]),
        json={"job_title": "Senior Growth Strategist"},
    )
    assert hr_edit.status_code == 200
    assert hr_edit.json()["job_title"] == "Senior Growth Strategist"

    # IT unlocks account -> Rohan can log in again
    it_unlock = client.patch(
        f"/api/users/{rohan_id}/status",
        headers=it_headers,
        json={"action": "unlock", "reason": "Verified identity via IT desk"},
    )
    assert it_unlock.status_code == 200
    assert it_unlock.json()["is_locked"] is False

    rohan_session = _login(client, target_email)
    rohan_access = rohan_session["access_token"]
    rohan_refresh = client.cookies["surge_refresh_token"]

    # Neither HR nor IT can directly deactivate an account without the request workflow
    for actor_hdrs in (_auth_header(hr["access_token"]), it_headers):
        direct_deact = client.patch(
            f"/api/users/{rohan_id}/status",
            headers=actor_hdrs,
            json={"action": "deactivate", "reason": "Trying direct bypass"},
        )
        assert direct_deact.status_code == 403

    # IT cannot submit a deactivation request (HR is source of truth)
    assert (
        client.post(
            "/api/account-requests/lifecycle",
            headers=it_headers,
            json={"target_user_id": rohan_id, "request_type": "deactivation", "reason": "IT attempt"},
        ).status_code
        == 403
    )

    # HR submits deactivation request -> IT approves -> kills BOTH access & refresh tokens immediately
    deact_req = client.post(
        "/api/account-requests/lifecycle",
        headers=_auth_header(hr["access_token"]),
        json={
            "target_user_id": rohan_id,
            "request_type": "deactivation",
            "reason": "Offboarding completed",
        },
    )
    assert deact_req.status_code == 201, deact_req.text

    deact_approve = client.post(
        f"/api/account-requests/{deact_req.json()['id']}/review",
        headers=it_headers,
        json={"decision": "approve", "review_note": "Revoked access and disabled SSO"},
    )
    assert deact_approve.status_code == 200
    assert deact_approve.json()["status"] == "approved"

    assert client.get("/api/auth/me", headers=_auth_header(rohan_access)).status_code == 401
    _use_refresh_cookie(client, rohan_refresh)
    assert client.post("/api/auth/refresh").status_code == 401


def test_standalone_project_manager_role_and_sector_isolation(test_env):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    hr_mgr = _login(client, "hr.manager@surge.global")
    it_mgr = _login(client, "it.manager@surge.global")

    tech_headers = _auth_header(tech_mgr["access_token"])
    hr_headers = _auth_header(hr_mgr["access_token"])
    it_headers = _auth_header(it_mgr["access_token"])

    # Tech manager sees only Technology users (including Technology Project Managers)
    tech_staff = client.get("/api/users", headers=tech_headers)
    assert tech_staff.status_code == 200
    assert all(u["department_code"] == "technology" for u in tech_staff.json())

    # Tech manager cannot query Design users -> 403
    assert client.get("/api/users?department_code=design", headers=tech_headers).status_code == 403

    # Seeded Alex Rivera is a standalone project_manager answering directly to Sarah Chen
    alex_login = _login(client, "alex.rivera@surge.global")
    assert alex_login["user"]["role"] == "project_manager"
    assert alex_login["user"]["manager_name"] == "Sarah Chen"
    assert alex_login["user"]["capabilities"]["is_project_manager"] is True

    # Internal departments (IT, HR, Leadership) CANNOT have project_manager role -> 400
    for internal_dept in ("it", "hr", "leadership"):
        bad_pm = client.post(
            "/api/account-requests/onboarding",
            headers=hr_headers,
            json={
                "email": f"pm.{internal_dept}@surge.global",
                "full_name": "Invalid Internal PM",
                "role": "project_manager",
                "department_code": internal_dept,
                "job_title": "PM",
                "reason": "Testing internal department PM block",
            },
        )
        assert bad_pm.status_code == 400

    # HR submits onboarding request for a standalone Project Manager in Robotics -> IT approves
    pm_req = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "robotics.pm@surge.global",
            "full_name": "Kiran Fernando",
            "role": "project_manager",
            "department_code": "robotics",
            "job_title": "Robotics Delivery PM",
            "reason": "New Robotics Project Manager hire",
        },
    )
    assert pm_req.status_code == 201, pm_req.text
    approve = client.post(
        f"/api/account-requests/{pm_req.json()['id']}/review",
        headers=it_headers,
        json={"decision": "approve", "initial_password": "SurgeValid#2026"},
    )
    assert approve.status_code == 200

    kiran = _login(client, "robotics.pm@surge.global", "SurgeValid#2026")["user"]
    assert kiran["role"] == "project_manager"
    assert kiran["department_code"] == "robotics"
    assert kiran["manager_name"] == "Dineth Jayawardena"
    assert kiran["capabilities"]["is_project_manager"] is True


def test_audit_log_rbac(test_env):
    client, _ = test_env

    # Audit logs: IT, HR, Leadership allowed; Sector Manager & Employee denied
    for allowed_email in ("it.manager@surge.global", "hr.manager@surge.global", "elena.vance@surge.global"):
        sess = _login(client, allowed_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 200

    for denied_email in ("tech.manager@surge.global", "alex.rivera@surge.global"):
        sess = _login(client, denied_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 403


def test_strong_password_policy_enforcement(test_env):
    client, _ = test_env
    alex = _login(client, "alex.rivera@surge.global")
    headers = _auth_header(alex["access_token"])

    weak_passwords = [
        "Surge2026!",         # too short (10 chars)
        "SurgeGlobal2026",    # missing symbol
        "surgeglobal2026!",   # missing uppercase
        "SURGEGLOBAL2026!",   # missing lowercase
        "SurgeGlobalPass!",   # missing number
    ]
    for weak in weak_passwords:
        resp = client.put(
            "/api/auth/me/password",
            headers=headers,
            json={"current_password": DEFAULT_DEMO_PASSWORD, "new_password": weak},
        )
        assert resp.status_code in (400, 422), f"Expected weak password {weak!r} to be rejected"

    # Strong 12+ char password with upper, lower, number & symbol succeeds
    ok = client.put(
        "/api/auth/me/password",
        headers=headers,
        json={"current_password": DEFAULT_DEMO_PASSWORD, "new_password": "SurgeStrong#2026"},
    )
    assert ok.status_code == 200, ok.text
    assert _login(client, "alex.rivera@surge.global", "SurgeStrong#2026")["user"]["email"] == "alex.rivera@surge.global"
