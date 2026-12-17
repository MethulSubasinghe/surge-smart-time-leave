import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import create_app
from app.modules.integrations.models import OrgWorktoolConnection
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


def _login(client: TestClient, email: str) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": DEFAULT_DEMO_PASSWORD})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_it_only_worktool_connections_encryption_and_public_status(test_env):
    client, SessionFactory = test_env
    it = _login(client, "it.manager@surge.global")
    hr = _login(client, "hr.manager@surge.global")
    tech_mgr = _login(client, "tech.manager@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")
    lead = _login(client, "elena.vance@surge.global")

    it_hdrs = _auth(it["access_token"])
    assert it["user"]["capabilities"]["can_manage_integrations"] is True
    assert hr["user"]["capabilities"]["can_manage_integrations"] is False

    # Non-IT roles CANNOT view IT integration secrets or configure company worktools -> 403
    for non_it in (hr, tech_mgr, alex_pm, lead):
        hdrs = _auth(non_it["access_token"])
        assert client.get("/api/integrations/org", headers=hdrs).status_code == 403
        assert (
            client.put(
                "/api/integrations/org/google_calendar",
                headers=hdrs,
                json={"base_url": "surge.global", "api_token": "secret-token-1234"},
            ).status_code
            == 403
        )
        assert client.delete("/api/integrations/org/jira", headers=hdrs).status_code == 403
        # Non-IT roles CAN view safe non-secret public status (all 4 start cleanly disconnected)
        pub = client.get("/api/integrations/org/status", headers=hdrs)
        assert pub.status_code == 200
        assert len(pub.json()) == 4
        assert all(item["status"] == "disconnected" for item in pub.json())

    # IT connects company Google Calendar AND Outlook Calendar -> secrets encrypted at rest
    raw_secret = "google-oauth-client-secret-9988"
    cal_resp = client.put(
        "/api/integrations/org/google_calendar",
        headers=it_hdrs,
        json={
            "display_name": "Google Calendar (Workspace)",
            "base_url": "surge.global",
            "organization_name": "primary",
            "account_email": "calendar-admin@surge.global",
            "auth_mode": "oauth2",
            "api_token": raw_secret,
            "calendar_filter_keyword": "surge",
        },
    )
    assert cal_resp.status_code == 200, cal_resp.text
    body = cal_resp.json()
    assert body["status"] == "connected"
    assert body["has_secret"] is True
    assert body["secret_hint"].endswith("9988")
    assert raw_secret not in str(body)

    outlook_resp = client.put(
        "/api/integrations/org/outlook_calendar",
        headers=it_hdrs,
        json={
            "display_name": "Microsoft Outlook / 365 Calendar",
            "base_url": "surge.global",
            "organization_name": "surge-tenant-id-001",
            "account_email": "it-calendar@surge.global",
            "auth_mode": "oauth2",
            "api_token": "azure-client-app-id-4455",
            "secondary_secret": "azure-client-secret-7788",
        },
    )
    assert outlook_resp.status_code == 200, outlook_resp.text
    assert outlook_resp.json()["status"] == "connected"
    assert outlook_resp.json()["has_secondary_secret"] is True

    # Confirm DB stores Fernet ciphertext (not plaintext)
    db = SessionFactory()
    try:
        row = db.query(OrgWorktoolConnection).filter(OrgWorktoolConnection.provider == "google_calendar").first()
        assert row is not None
        assert row.secret_encrypted != raw_secret
        assert len(row.secret_encrypted) > 40
    finally:
        db.close()

    # IT disconnects Google Calendar -> credentials wiped
    disc = client.delete("/api/integrations/org/google_calendar", headers=it_hdrs)
    assert disc.status_code == 200
    assert disc.json()["status"] == "disconnected"
    assert disc.json()["has_secret"] is False


def test_manager_assign_employees_and_pm_to_it_resource_access_workflow(test_env):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    design_mgr = _login(client, "design.manager@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")
    nina_pm = _login(client, "nina.kaur@surge.global")
    it_mgr = _login(client, "it.manager@surge.global")
    hr_mgr = _login(client, "hr.manager@surge.global")
    daniel = _login(client, "daniel.okafor@surge.global")
    liam = _login(client, "liam.perera@surge.global")
    lead = _login(client, "elena.vance@surge.global")

    tech_hdrs = _auth(tech_mgr["access_token"])
    design_hdrs = _auth(design_mgr["access_token"])
    alex_hdrs = _auth(alex_pm["access_token"])
    nina_hdrs = _auth(nina_pm["access_token"])
    it_hdrs = _auth(it_mgr["access_token"])
    hr_hdrs = _auth(hr_mgr["access_token"])
    daniel_hdrs = _auth(daniel["access_token"])

    # Locate seeded active TECH-ATLAS and pending DES-AURORA
    lead_projects = client.get("/api/projects", headers=_auth(lead["access_token"])).json()
    atlas = next(p for p in lead_projects if p["code"] == "TECH-ATLAS")
    aurora = next(p for p in lead_projects if p["code"] == "DES-AURORA")

    # 1. Manager: Assign Employee to a Project
    # Cannot assign to pending_approval project -> 400
    assert (
        client.post(
            f"/api/projects/{aurora['id']}/members",
            headers=design_hdrs,
            json={"user_id": liam["user"]["id"], "role_on_project": "Designer"},
        ).status_code
        == 400
    )

    # Technology Manager CANNOT assign a Design employee -> 403
    assert (
        client.post(
            f"/api/projects/{atlas['id']}/members",
            headers=tech_hdrs,
            json={"user_id": liam["user"]["id"], "role_on_project": "Cross-Sector"},
        ).status_code
        == 403
    )

    # PM, HR, IT, Base Employee CANNOT assign employees to projects -> 403
    for non_mgr in (alex_hdrs, hr_hdrs, it_hdrs, daniel_hdrs):
        assert (
            client.post(
                f"/api/projects/{atlas['id']}/members",
                headers=non_mgr,
                json={"user_id": daniel["user"]["id"], "role_on_project": "Dev"},
            ).status_code
            == 403
        )

    # Daniel sees his assigned active project via /my-assignments (while /api/projects stays 403)
    my_projs = client.get("/api/projects/my-assignments", headers=daniel_hdrs)
    assert my_projs.status_code == 200
    assert any(p["code"] == "TECH-ATLAS" for p in my_projs.json())

    # Remove Daniel then re-assign Daniel cleanly
    members = client.get(f"/api/projects/{atlas['id']}/members", headers=tech_hdrs).json()
    daniel_member = next(m for m in members if m["user_id"] == daniel["user"]["id"])
    assert client.delete(f"/api/projects/{atlas['id']}/members/{daniel_member['id']}", headers=tech_hdrs).status_code == 200

    # While unassigned, PM CANNOT request resource access for Daniel -> 400
    assert (
        client.post(
            f"/api/projects/{atlas['id']}/resource-requests",
            headers=alex_hdrs,
            json={
                "target_user_id": daniel["user"]["id"],
                "provider": "jira",
                "resource_identifier": "ATLAS",
                "access_level": "write",
                "justification": "Needs Jira sprint board access",
            },
        ).status_code
        == 400
    )

    # Sector Manager assigns Daniel back onto TECH-ATLAS -> 201
    assigned = client.post(
        f"/api/projects/{atlas['id']}/members",
        headers=tech_hdrs,
        json={"user_id": daniel["user"]["id"], "role_on_project": "Senior API Engineer"},
    )
    assert assigned.status_code == 201, assigned.text

    # 2. PM -> IT: Request & Grant Project Resource Access
    # Requesting disconnected Jira or Google Calendar -> 400 until IT connects them
    assert (
        client.post(
            f"/api/projects/{atlas['id']}/resource-requests",
            headers=alex_hdrs,
            json={
                "target_user_id": daniel["user"]["id"],
                "provider": "jira",
                "resource_identifier": "ATLAS",
                "access_level": "write",
                "justification": "Needs Jira sprint board access",
            },
        ).status_code
        == 400
    )

    # IT connects Surge's Jira Cloud site first
    jira_connect = client.put(
        "/api/integrations/org/jira",
        headers=it_hdrs,
        json={
            "display_name": "Surge Jira Cloud",
            "base_url": "https://surgeglobal.atlassian.net",
            "account_email": "it-admin@surge.global",
            "api_token": "ATATT3x-test-jira-token-1234",
            "default_project_key": "ATLAS",
        },
    )
    assert jira_connect.status_code == 200, jira_connect.text

    # Non-assigned PM (Nina), Tech Manager, HR, IT cannot submit resource access requests on TECH-ATLAS -> 403
    for unauth in (nina_hdrs, tech_hdrs, hr_hdrs, it_hdrs):
        assert (
            client.post(
                f"/api/projects/{atlas['id']}/resource-requests",
                headers=unauth,
                json={
                    "target_user_id": daniel["user"]["id"],
                    "provider": "jira",
                    "resource_identifier": "ATLAS",
                    "access_level": "write",
                    "justification": "Unauthorized attempt",
                },
            ).status_code
            == 403
        )

    # Assigned PM (Alex) submits Jira resource access request for assigned member Daniel -> 201
    req_resp = client.post(
        f"/api/projects/{atlas['id']}/resource-requests",
        headers=alex_hdrs,
        json={
            "target_user_id": daniel["user"]["id"],
            "provider": "jira",
            "resource_identifier": "ATLAS",
            "access_level": "write",
            "justification": "Assigned Senior API Engineer needs Jira sprint board access.",
        },
    )
    assert req_resp.status_code == 201, req_resp.text
    req_id = req_resp.json()["id"]

    # HR cannot view project resource access requests -> 403
    assert client.get("/api/projects/resource-requests", headers=hr_hdrs).status_code == 403

    # Non-IT roles CANNOT grant resource access -> 403
    for non_it in (alex_hdrs, tech_hdrs, hr_hdrs, _auth(lead["access_token"])):
        assert (
            client.post(
                f"/api/projects/resource-requests/{req_id}/review",
                headers=non_it,
                json={"decision": "grant", "review_note": "Trying to self-grant"},
            ).status_code
            == 403
        )

    # IT grants resource access -> status becomes 'granted' and sync status recorded
    granted = client.post(
        f"/api/projects/resource-requests/{req_id}/review",
        headers=it_hdrs,
        json={"decision": "grant", "review_note": "Verified project assignment and granted Jira ATLAS access"},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["status"] == "granted"
    assert granted.json()["reviewed_by_it_id"] == it_mgr["user"]["id"]

    # Daniel sees his own granted access record
    daniel_reqs = client.get("/api/projects/resource-requests", headers=daniel_hdrs)
    assert daniel_reqs.status_code == 200
    assert any(r["id"] == req_id and r["status"] == "granted" for r in daniel_reqs.json())

    # IT revokes access with audit reason -> status becomes 'revoked'
    revoked = client.post(
        f"/api/projects/resource-requests/{req_id}/revoke",
        headers=it_hdrs,
        json={"reason": "Rotating project permissions"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
