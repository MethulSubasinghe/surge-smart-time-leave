from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.main import create_app
from app.modules.identity.models import User
from app.seed import seed_surge_organization
from tests.google_auth_helpers import (
    IT_MANAGER_EMAIL,
    configure_test_google_oauth,
    google_sso_callback,
    google_sso_login,
)


@pytest.fixture()
def test_env():
    configure_test_google_oauth()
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


def _login(client: TestClient, email: str) -> dict:
    return google_sso_login(client, email)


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


def test_google_sso_only_blocks_passwords_demo_unprovisioned_and_code_replay(test_env):
    client, _ = test_env

    # Public Google config reports personal accounts allowed temporarily (allowed_domains == [])
    cfg = client.get("/api/auth/google/config")
    assert cfg.status_code == 200
    assert cfg.json()["configured"] is True
    assert cfg.json()["personal_accounts_allowed"] is True

    # Password login is completely disabled (403); demo login obeys ENABLE_DEMO_LOGIN flag
    assert (
        client.post(
            "/api/auth/login",
            json={"email": IT_MANAGER_EMAIL, "password": "AnyPassword#2026"},
        ).status_code
        == 403
    )
    settings = get_settings()
    settings.enable_demo_login = True
    assert len(client.get("/api/auth/demo-accounts").json()) >= 1
    assert client.post("/api/auth/demo-login", json={"email": IT_MANAGER_EMAIL}).status_code == 200

    settings.enable_demo_login = False
    try:
        assert client.post("/api/auth/demo-login", json={"email": IT_MANAGER_EMAIL}).status_code == 403
        assert client.get("/api/auth/demo-accounts").json() == []
    finally:
        settings.enable_demo_login = True

    # Unprovisioned personal Gmail is denied on Google OAuth callback (no self-signup)
    unprov = google_sso_callback(client, "stranger.personal@gmail.com")
    assert unprov.status_code == 302
    qs = parse_qs(urlparse(unprov.headers["location"]).query)
    assert "auth_error" in qs
    assert "No Surge account is provisioned" in qs["auth_error"][0]

    # Bootstrap IT Manager (methulrs@gmail.com) authenticates via Google SSO
    cb = google_sso_callback(client, IT_MANAGER_EMAIL)
    assert cb.status_code == 302
    code = parse_qs(urlparse(cb.headers["location"]).query)["google_code"][0]

    ex = client.post("/api/auth/google/exchange", json={"code": code})
    assert ex.status_code == 200, ex.text
    it_user = ex.json()["user"]
    assert it_user["email"] == IT_MANAGER_EMAIL
    assert it_user["department_code"] == "it"
    assert it_user["role"] == "manager"
    assert it_user["google_linked"] is True

    # Replaying the single-use Google exchange code fails with 401
    replay = client.post("/api/auth/google/exchange", json={"code": code})
    assert replay.status_code == 401

    # Password change and IT password reset endpoints are disabled (403)
    it_hdrs = _auth_header(ex.json()["access_token"])
    assert (
        client.put(
            "/api/auth/me/password",
            headers=it_hdrs,
            json={"current_password": "OldPassword#123", "new_password": "NewPassword#1234"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/users/{it_user['id']}/reset-password",
            headers=it_hdrs,
            json={"new_password": "NewPassword#1234", "reason": "Testing disabled reset"},
        ).status_code
        == 403
    )

    # Optional domain restriction blocks personal @gmail.com when GOOGLE_ALLOWED_DOMAINS is set
    settings = get_settings()
    settings.google_allowed_domains = "surge.global"
    try:
        restricted_cb = google_sso_callback(client, IT_MANAGER_EMAIL)
        restricted_qs = parse_qs(urlparse(restricted_cb.headers["location"]).query)
        assert "auth_error" in restricted_qs
        assert "surge.global" in restricted_qs["auth_error"][0]
    finally:
        settings.google_allowed_domains = ""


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
    it = _login(client, IT_MANAGER_EMAIL)
    it_headers = _auth_header(it["access_token"])
    for actor_headers in (headers, it_headers):
        direct_create = client.post(
            "/api/users",
            headers=actor_headers,
            json={
                "email": "bypass.attempt@gmail.com",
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
            "email": "invalid.lead@gmail.com",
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
            "email": "second.design.mgr@gmail.com",
            "full_name": "Second Design Mgr",
            "role": "manager",
            "department_code": "design",
            "job_title": "Co-Manager",
            "reason": "Testing duplicate manager",
        },
    )
    assert dup_mgr.status_code == 409


def test_hr_to_it_passwordless_google_onboarding_and_contract_defaults(test_env):
    client, _ = test_env
    hr = _login(client, "hr.manager@surge.global")
    it = _login(client, IT_MANAGER_EMAIL)
    hr_headers = _auth_header(hr["access_token"])
    it_headers = _auth_header(it["access_token"])

    # IT CANNOT submit an onboarding request on its own
    it_onboard = client.post(
        "/api/account-requests/onboarding",
        headers=it_headers,
        json={
            "email": "shadow.it@gmail.com",
            "full_name": "Shadow Account",
            "role": "employee",
            "department_code": "it",
            "job_title": "Admin",
            "reason": "IT trying to self-create",
        },
    )
    assert it_onboard.status_code == 403

    # HR submits part-time onboarding request using a personal Gmail account -> defaults to 20h/wk
    pt_req_resp = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "tariq.fernando@gmail.com",
            "full_name": "Tariq Fernando",
            "role": "employee",
            "department_code": "marketing",
            "job_title": "Content Specialist",
            "employment_type": "part_time",
            "reason": "Approved Marketing Q1 hire (personal Gmail temporarily)",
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
        json={"decision": "approve"},
    )
    assert hr_self_approve.status_code == 403

    # IT approves WITHOUT any initial password (pure passwordless Google SSO)
    it_approve = client.post(
        f"/api/account-requests/{pt_req['id']}/review",
        headers=it_headers,
        json={
            "decision": "approve",
            "review_note": "Provisioned Google SSO access",
        },
    )
    assert it_approve.status_code == 200, it_approve.text
    approved = it_approve.json()
    assert approved["status"] == "approved"
    assert approved["target_user_id"] is not None

    # New employee can immediately sign in via Google SSO and is linked to Marketing Manager
    tariq_login = _login(client, "tariq.fernando@gmail.com")
    assert tariq_login["user"]["weekly_capacity_hours"] == 20.0
    assert tariq_login["user"]["paid_leave_eligible"] is True
    assert tariq_login["user"]["manager_name"] == "Kavya Silva"
    assert tariq_login["user"]["google_linked"] is True

    # Consultant onboarding with custom 24h cap & fixed end date
    cons_req = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "sora.takahashi@gmail.com",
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
        json={"decision": "approve"},
    )
    assert cons_approve.status_code == 200
    sora = _login(client, "sora.takahashi@gmail.com")["user"]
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
    it_session = _login(client, IT_MANAGER_EMAIL)
    logs = client.get(
        "/api/security/audit-logs?event_type=auth.token_reuse_detected",
        headers=_auth_header(it_session["access_token"]),
    )
    assert logs.status_code == 200
    assert len(logs.json()) >= 1


def test_lockout_it_unlock_hr_email_update_and_deactivation_kills_sessions(test_env):
    client, SessionFactory = test_env
    target_email = "rohan.dias@surge.global"

    # Simulate a temporarily locked account -> Google SSO blocks sign-in with auth_error
    db = SessionFactory()
    rohan_row = db.query(User).filter(User.email == target_email).first()
    assert rohan_row is not None
    rohan_id = rohan_row.id
    rohan_row.locked_until = datetime.now(timezone.utc) + timedelta(minutes=15)
    db.commit()
    db.close()

    locked_cb = google_sso_callback(client, target_email)
    locked_qs = parse_qs(urlparse(locked_cb.headers["location"]).query)
    assert "auth_error" in locked_qs
    assert "locked" in locked_qs["auth_error"][0].lower()

    # HR cannot unlock accounts (IT-only security op)
    hr = _login(client, "hr.manager@surge.global")
    hr_unlock = client.patch(
        f"/api/users/{rohan_id}/status",
        headers=_auth_header(hr["access_token"]),
        json={"action": "unlock", "reason": "User called HR"},
    )
    assert hr_unlock.status_code == 403

    # IT CANNOT edit user profile/contract details (strictly HR-only)
    it = _login(client, IT_MANAGER_EMAIL)
    it_headers = _auth_header(it["access_token"])
    assert it["user"]["capabilities"]["can_edit_users"] is False
    assert hr["user"]["capabilities"]["can_edit_users"] is True

    it_edit = client.patch(
        f"/api/users/{rohan_id}",
        headers=it_headers,
        json={"job_title": "Unauthorized IT Edit"},
    )
    assert it_edit.status_code == 403

    # HR CAN edit user details including updating their Google email
    hr_edit = client.patch(
        f"/api/users/{rohan_id}",
        headers=_auth_header(hr["access_token"]),
        json={"job_title": "Senior Growth Strategist", "email": "rohan.dias@gmail.com"},
    )
    assert hr_edit.status_code == 200
    assert hr_edit.json()["job_title"] == "Senior Growth Strategist"
    assert hr_edit.json()["email"] == "rohan.dias@gmail.com"

    # IT unlocks account -> Rohan can sign in via Google using his updated Gmail
    it_unlock = client.patch(
        f"/api/users/{rohan_id}/status",
        headers=it_headers,
        json={"action": "unlock", "reason": "Verified identity via IT desk"},
    )
    assert it_unlock.status_code == 200
    assert it_unlock.json()["is_locked"] is False

    rohan_session = _login(client, "rohan.dias@gmail.com")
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

    # HR submits deactivation request -> IT approves -> kills BOTH access & refresh tokens + blocks Google SSO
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

    deact_cb = google_sso_callback(client, "rohan.dias@gmail.com")
    deact_qs = parse_qs(urlparse(deact_cb.headers["location"]).query)
    assert "auth_error" in deact_qs
    assert "no surge account" in deact_qs["auth_error"][0].lower()

    # Email is immediately reusable in a fresh HR onboarding request
    re_onboard = client.post(
        "/api/account-requests/onboarding",
        headers=_auth_header(hr["access_token"]),
        json={
            "email": "rohan.dias@gmail.com",
            "full_name": "Rohan Dias",
            "role": "employee",
            "department_code": "marketing",
            "job_title": "Growth Specialist",
            "reason": "Rehired into Marketing",
        },
    )
    assert re_onboard.status_code == 201, re_onboard.text


def test_standalone_project_manager_role_and_sector_isolation(test_env):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    hr_mgr = _login(client, "hr.manager@surge.global")
    it_mgr = _login(client, IT_MANAGER_EMAIL)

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
                "email": f"pm.{internal_dept}@gmail.com",
                "full_name": "Invalid Internal PM",
                "role": "project_manager",
                "department_code": internal_dept,
                "job_title": "PM",
                "reason": "Testing internal department PM block",
            },
        )
        assert bad_pm.status_code == 400

    # HR submits onboarding request for a standalone Project Manager in Robotics -> IT approves (passwordless)
    pm_req = client.post(
        "/api/account-requests/onboarding",
        headers=hr_headers,
        json={
            "email": "robotics.pm@gmail.com",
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
        json={"decision": "approve"},
    )
    assert approve.status_code == 200

    kiran = _login(client, "robotics.pm@gmail.com")["user"]
    assert kiran["role"] == "project_manager"
    assert kiran["department_code"] == "robotics"
    assert kiran["manager_name"] == "Dineth Jayawardena"
    assert kiran["capabilities"]["is_project_manager"] is True


def test_audit_log_rbac(test_env):
    client, _ = test_env

    # Audit logs: IT, HR, Leadership allowed; Sector Manager & Employee denied
    for allowed_email in (IT_MANAGER_EMAIL, "hr.manager@surge.global", "elena.vance@surge.global"):
        sess = _login(client, allowed_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 200

    for denied_email in ("tech.manager@surge.global", "alex.rivera@surge.global"):
        sess = _login(client, denied_email)
        assert client.get("/api/security/audit-logs", headers=_auth_header(sess["access_token"])).status_code == 403


def test_it_provisions_google_email_and_org_jira_github_on_onboarding_and_existing_users(test_env):
    client, _ = test_env
    hr = _login(client, "hr.manager@surge.global")
    it = _login(client, IT_MANAGER_EMAIL)
    hr_hdrs = _auth_header(hr["access_token"])
    it_hdrs = _auth_header(it["access_token"])

    # HR submits onboarding details WITHOUT pre-creating an email (IT creates the Google account)
    req_resp = client.post(
        "/api/account-requests/onboarding",
        headers=hr_hdrs,
        json={
            "full_name": "Nimal Perera",
            "role": "employee",
            "department_code": "technology",
            "job_title": "Full-Stack Engineer",
            "employment_type": "full_time",
            "reason": "New Technology engineering hire",
        },
    )
    assert req_resp.status_code == 201, req_resp.text
    req_id = req_resp.json()["id"]
    assert req_resp.json()["payload_json"]["email"] == ""

    # IT cannot approve without entering the created Google account email -> 400
    missing_email = client.post(
        f"/api/account-requests/{req_id}/review",
        headers=it_hdrs,
        json={"decision": "approve"},
    )
    assert missing_email.status_code == 400

    # IT provisions Google account + links company Jira site & GitHub organization (site/org level only)
    approved = client.post(
        f"/api/account-requests/{req_id}/review",
        headers=it_hdrs,
        json={
            "decision": "approve",
            "provisioned_email": "nimal.perera@gmail.com",
            "link_jira_site": True,
            "link_github_org": True,
            "github_username": "nimal-dev",
            "review_note": "Created Google account and sent org invites",
        },
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["payload_json"]["email"] == "nimal.perera@gmail.com"
    assert body["payload_json"]["provisioning"]["jira_site_linked"] is True
    assert body["payload_json"]["provisioning"]["github_org_linked"] is True

    # Newly provisioned user signs in via Google SSO and reflects Jira site + GitHub org link flags
    nimal = _login(client, "nimal.perera@gmail.com")["user"]
    assert nimal["email"] == "nimal.perera@gmail.com"
    assert nimal["jira_site_linked"] is True
    assert nimal["github_org_linked"] is True
    assert nimal["github_username"] == "nimal-dev"

    # Existing user org worktool linking is IT-only (HR -> 403, IT -> 200)
    alex = _login(client, "alex.rivera@surge.global")["user"]
    assert (
        client.post(
            f"/api/users/{alex['id']}/provision-worktools",
            headers=hr_hdrs,
            json={"link_jira_site": True, "link_github_org": True},
        ).status_code
        == 403
    )
    it_link = client.post(
        f"/api/users/{alex['id']}/provision-worktools",
        headers=it_hdrs,
        json={
            "link_jira_site": True,
            "link_github_org": True,
            "github_username": "alex-rivera",
            "note": "Linked existing PM to company Jira site & GitHub org",
        },
    )
    assert it_link.status_code == 200, it_link.text
    assert it_link.json()["user"]["jira_site_linked"] is True
    assert it_link.json()["user"]["github_org_linked"] is True
    assert it_link.json()["user"]["github_username"] == "alex-rivera"


def test_hr_initiated_termination_removes_jira_site_and_github_org_access(test_env, monkeypatch):
    import httpx
    from app.modules.integrations.service import integrations_service

    client, SessionFactory = test_env
    hr = _login(client, "hr.manager@surge.global")
    it = _login(client, IT_MANAGER_EMAIL)
    hr_hdrs = _auth_header(hr["access_token"])
    it_hdrs = _auth_header(it["access_token"])

    # IT connects company Jira Cloud + GitHub Org
    assert (
        client.put(
            "/api/integrations/org/jira",
            headers=it_hdrs,
            json={
                "base_url": "https://surgeglobal.atlassian.net",
                "account_email": "it-admin@surge.global",
                "api_token": "jira-test-token-9999",
            },
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/integrations/org/github",
            headers=it_hdrs,
            json={
                "organization_name": "Surge-Global-PPPM",
                "api_token": "ghp-test-token-9999",
            },
        ).status_code
        == 200
    )

    # Mark target user as linked to Jira site and GitHub org
    daniel = _login(client, "daniel.okafor@surge.global")["user"]
    db = SessionFactory()
    try:
        row = db.query(User).filter(User.id == daniel["id"]).first()
        assert row is not None
        row.jira_site_linked = True
        row.jira_account_id = "jira-acc-daniel-01"
        row.github_org_linked = True
        row.github_username = "daniel-okafor"
        db.commit()
    finally:
        db.close()

    # IT STILL cannot initiate termination without HR
    assert (
        client.post(
            "/api/account-requests/lifecycle",
            headers=it_hdrs,
            json={
                "target_user_id": daniel["id"],
                "request_type": "deactivation",
                "reason": "IT trying to initiate termination",
            },
        ).status_code
        == 403
    )

    # HR initiates termination request
    term_req = client.post(
        "/api/account-requests/lifecycle",
        headers=hr_hdrs,
        json={
            "target_user_id": daniel["id"],
            "request_type": "deactivation",
            "reason": "Employee resigned — final day completed",
        },
    )
    assert term_req.status_code == 201, term_req.text
    req_data = term_req.json()
    assert req_data["payload_json"]["github_username"] == "daniel-okafor"
    assert req_data["payload_json"]["jira_site_linked"] is True
    assert req_data["payload_json"]["github_org_linked"] is True

    # Intercept outbound Jira & GitHub API calls during IT approval
    called: list[tuple[str, str]] = []

    class FakeResponse:
        def __init__(self, status_code: int, body=None):
            self.status_code = status_code
            self._body = body if body is not None else {}

        def json(self):
            return self._body

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, headers=None):
            called.append(("GET", url))
            if url.endswith("/orgs/Surge-Global-PPPM/invitations"):
                return FakeResponse(200, [{"id": 77, "email": "daniel.okafor@surge.global"}])
            return FakeResponse(200, [])

        def delete(self, url, params=None, headers=None):
            called.append(("DELETE", url))
            if url.endswith("/rest/api/3/user") and (params or {}).get("accountId") == "jira-acc-daniel-01":
                return FakeResponse(204)
            if url.endswith("/orgs/Surge-Global-PPPM/invitations/77"):
                return FakeResponse(204)
            if url.endswith("/orgs/Surge-Global-PPPM/memberships/daniel-okafor"):
                return FakeResponse(204)
            return FakeResponse(404)

    monkeypatch.setattr(httpx, "Client", FakeClient)

    # IT approves HR termination with Jira + GitHub org removal enabled
    approve = client.post(
        f"/api/account-requests/{req_data['id']}/review",
        headers=it_hdrs,
        json={
            "decision": "approve",
            "unlink_jira_site": True,
            "unlink_github_org": True,
            "review_note": "Deactivated SSO and removed Jira + GitHub org access",
        },
    )
    assert approve.status_code == 200, approve.text
    body = approve.json()
    assert body["status"] == "approved"
    deprov = body["payload_json"]["deprovisioning"]
    assert deprov["jira_unlinked"] is True
    assert deprov["jira_status"] == "removed_live"
    assert deprov["github_unlinked"] is True
    assert deprov["github_status"] == "removed_live"

    assert ("DELETE", "https://surgeglobal.atlassian.net/rest/api/3/user") in called
    assert ("DELETE", "https://api.github.com/orgs/Surge-Global-PPPM/invitations/77") in called
    assert ("DELETE", "https://api.github.com/orgs/Surge-Global-PPPM/memberships/daniel-okafor") in called

    # Verify user row was permanently deleted and email can be reused immediately
    db = SessionFactory()
    try:
        updated = db.query(User).filter(User.id == daniel["id"]).first()
        assert updated is None
    finally:
        db.close()

    reuse_resp = client.post(
        "/api/account-requests/onboarding",
        headers=hr_hdrs,
        json={
            "email": "daniel.okafor@surge.global",
            "full_name": "Daniel Okafor",
            "role": "employee",
            "department_code": "technology",
            "job_title": "Engineer",
            "reason": "Re-onboarding with reused email",
        },
    )
    assert reuse_resp.status_code == 201, reuse_resp.text

    # Keep flake8/pyflakes happy if integrations_service unused
    assert integrations_service is not None
