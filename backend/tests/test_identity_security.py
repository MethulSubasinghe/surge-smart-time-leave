import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.main import create_app
from app.modules.identity.contracts import identity_contract
from app.modules.identity.models import PmElevation
from app.modules.identity.repository import identity_repo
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


def test_jwt_refresh_rotation_replay_detection_and_logout(test_env):
    client, _ = test_env
    session1 = _login(client, "alex.rivera@surge.global")
    old_refresh = session1["refresh_token"]

    # Rotate refresh token
    rotated = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert rotated.status_code == 200
    new_refresh = rotated.json()["refresh_token"]
    assert new_refresh != old_refresh

    # Replay the already-used old refresh token -> triggers family revocation!
    replay = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
    assert replay.status_code == 401
    assert "reuse" in replay.json()["detail"].lower()

    # The previously valid new_refresh from the same family must now ALSO be revoked!
    compromised = client.post("/api/auth/refresh", json={"refresh_token": new_refresh})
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
    rohan_refresh = rohan_session["refresh_token"]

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
    assert client.post("/api/auth/refresh", json={"refresh_token": rohan_refresh}).status_code == 401


def test_manager_scoped_pm_elevation_and_cross_department_isolation(test_env):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    design_mgr = _login(client, "design.manager@surge.global")
    hr_mgr = _login(client, "hr.manager@surge.global")

    tech_headers = _auth_header(tech_mgr["access_token"])
    design_headers = _auth_header(design_mgr["access_token"])
    hr_headers = _auth_header(hr_mgr["access_token"])

    # Tech manager sees only Technology users
    tech_staff = client.get("/api/users", headers=tech_headers)
    assert tech_staff.status_code == 200
    assert all(u["department_code"] == "technology" for u in tech_staff.json())

    # Tech manager cannot query Design users -> 403
    assert client.get("/api/users?department_code=design", headers=tech_headers).status_code == 403

    daniel = next(u for u in tech_staff.json() if u["email"] == "daniel.okafor@surge.global")

    # Design manager CANNOT elevate Technology employee -> 403
    cross_elev = client.post(
        "/api/pm-elevations",
        headers=design_headers,
        json={
            "user_id": daniel["id"],
            "project_scope_code": "SRG-CROSS",
            "project_scope_name": "Unauthorized Cross Dept",
        },
    )
    assert cross_elev.status_code == 403

    # HR manager & IT manager CANNOT grant PM elevations (internal depts have no delivery projects)
    it_mgr = _login(client, "it.manager@surge.global")
    it_headers = _auth_header(it_mgr["access_token"])
    assert it_mgr["user"]["capabilities"]["can_grant_pm_elevation"] is False
    assert hr_mgr["user"]["capabilities"]["can_grant_pm_elevation"] is False

    it_staff = client.get("/api/users?department_code=it&role=employee", headers=it_headers).json()
    hr_staff = client.get("/api/users?department_code=hr&role=employee", headers=hr_headers).json()

    assert (
        client.post(
            "/api/pm-elevations",
            headers=it_headers,
            json={
                "user_id": it_staff[0]["id"],
                "project_scope_code": "SRG-IT",
                "project_scope_name": "Internal IT Attempt",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/pm-elevations",
            headers=hr_headers,
            json={
                "user_id": hr_staff[0]["id"],
                "project_scope_code": "SRG-HR",
                "project_scope_name": "Internal HR Attempt",
            },
        ).status_code
        == 403
    )

    # Technology manager elevates Daniel within Technology
    elev = client.post(
        "/api/pm-elevations",
        headers=tech_headers,
        json={
            "user_id": daniel["id"],
            "project_scope_code": "SRG-AI",
            "project_scope_name": "AI Platform Rollout",
        },
    )
    assert elev.status_code == 201, elev.text
    elev_id = elev.json()["id"]

    # Daniel still answers to Sarah Chen (role remains employee + active PM scope)
    daniel_login = _login(client, "daniel.okafor@surge.global")
    assert daniel_login["user"]["role"] == "employee"
    assert daniel_login["user"]["manager_name"] == "Sarah Chen"
    assert daniel_login["user"]["capabilities"]["is_project_manager"] is True
    assert daniel_login["user"]["capabilities"]["can_grant_pm_elevation"] is False

    # An elevated Project Manager CANNOT elevate another employee or revoke elevations -> 403
    daniel_headers = _auth_header(daniel_login["access_token"])
    maya = next(u for u in tech_staff.json() if u["email"] == "maya.fernando@surge.global")
    assert (
        client.post(
            "/api/pm-elevations",
            headers=daniel_headers,
            json={
                "user_id": maya["id"],
                "project_scope_code": "SRG-PM-CHAIN",
                "project_scope_name": "Unauthorized PM Elevation",
            },
        ).status_code
        == 403
    )
    assert client.delete(f"/api/pm-elevations/{elev_id}", headers=daniel_headers).status_code == 403

    # Design manager CANNOT revoke Tech elevation -> 403
    assert client.delete(f"/api/pm-elevations/{elev_id}", headers=design_headers).status_code == 403

    # Technology manager revokes Daniel's PM elevation
    revoked = client.delete(f"/api/pm-elevations/{elev_id}", headers=tech_headers)
    assert revoked.status_code == 200
    assert revoked.json()["is_active"] is False


def test_strict_capacity_visibility_contract_and_audit_log_rbac(test_env):
    client, SessionFactory = test_env

    # Audit logs: IT, HR, Leadership allowed; Sector Manager & Employee denied
    for allowed_email in ("it.manager@surge.global", "hr.manager@surge.global", "elena.vance@surge.global"):
        sess = _login(client, allowed_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 200

    for denied_email in ("tech.manager@surge.global", "alex.rivera@surge.global"):
        sess = _login(client, denied_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 403

    # Verify strict capacity visibility contract
    db = SessionFactory()
    try:
        tech_mgr = identity_repo.get_user_by_email(db, "tech.manager@surge.global")
        design_mgr = identity_repo.get_user_by_email(db, "design.manager@surge.global")
        hr_mgr = identity_repo.get_user_by_email(db, "hr.manager@surge.global")
        alex_pm = identity_repo.get_user_by_email(db, "alex.rivera@surge.global")
        maya_emp = identity_repo.get_user_by_email(db, "maya.fernando@surge.global")
        assert tech_mgr and design_mgr and hr_mgr and alex_pm and maya_emp

        # Link Alex's seeded PM elevation to a concrete project_id
        alex_elev = db.query(PmElevation).filter(PmElevation.user_id == alex_pm.id, PmElevation.is_active.is_(True)).first()
        assert alex_elev is not None
        alex_elev.project_id = "proj-surge-core-001"
        db.commit()

        # Own Department Manager -> True
        assert identity_contract.can_view_employee_capacity(db, tech_mgr.id, maya_emp.id, {"proj-surge-core-001"}) is True
        # Elevated PM on Maya's project -> True
        assert identity_contract.can_view_employee_capacity(db, alex_pm.id, maya_emp.id, {"proj-surge-core-001"}) is True
        # Elevated PM when Maya is NOT on Alex's project -> False
        assert identity_contract.can_view_employee_capacity(db, alex_pm.id, maya_emp.id, {"proj-other-999"}) is False
        # HR -> NEVER allowed to view individual employee capacity
        assert identity_contract.can_view_employee_capacity(db, hr_mgr.id, maya_emp.id, {"proj-surge-core-001"}) is False
        # Unrelated Department Manager -> False
        assert identity_contract.can_view_employee_capacity(db, design_mgr.id, maya_emp.id, {"proj-surge-core-001"}) is False
    finally:
        db.close()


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
