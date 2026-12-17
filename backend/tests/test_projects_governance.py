import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import create_app
from app.modules.integrations.service import JiraProjectDTO, integrations_service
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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_jira_only_project_import_sync_github_link_and_no_manual_creation(test_env, monkeypatch):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    leadership = _login(client, "elena.vance@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")
    it_mgr = _login(client, "it.manager@surge.global")

    tech_hdrs = _auth(tech_mgr["access_token"])
    lead_hdrs = _auth(leadership["access_token"])
    pm_hdrs = _auth(alex_pm["access_token"])
    it_hdrs = _auth(it_mgr["access_token"])

    # Capabilities reflect Jira-only project model (no manual creation or leadership creation-approval)
    assert tech_mgr["user"]["capabilities"]["can_import_jira_projects"] is True
    assert leadership["user"]["capabilities"]["can_import_jira_projects"] is False
    assert leadership["user"]["capabilities"]["can_view_projects"] is True
    assert alex_pm["user"]["capabilities"]["can_view_projects"] is True
    assert alex_pm["user"]["capabilities"]["can_import_jira_projects"] is False

    # Zero fake seeded projects exist on startup
    assert client.get("/api/projects", headers=lead_hdrs).json() == []

    # Manual project creation endpoint POST /api/projects no longer exists (405 Method Not Allowed)
    manual_attempt = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={"code": "MANUAL", "name": "Should Fail", "project_manager_id": alex_pm["user"]["id"]},
    )
    assert manual_attempt.status_code == 405

    # Before IT connects Jira, fetching Jira catalog returns 400
    assert client.get("/api/projects/jira-catalog", headers=tech_hdrs).status_code == 400

    # IT connects Surge's Jira Cloud site
    connect = client.put(
        "/api/integrations/org/jira",
        headers=it_hdrs,
        json={
            "display_name": "Surge Jira Cloud",
            "base_url": "https://surge-demo.atlassian.net",
            "account_email": "it-admin@surge.global",
            "api_token": "ATATT3x-test-jira-token-9999",
        },
    )
    assert connect.status_code == 200, connect.text

    # Mock live Jira REST response returned by integrations_service.fetch_jira_projects
    live_jira_projects = [
        JiraProjectDTO(
            jira_project_id="10001",
            key="ATL",
            name="Atlas Cloud Platform",
            description="Drawn directly from Jira Cloud.",
            project_type="software",
            lead_name="Sarah Chen",
            jira_url="https://surge-demo.atlassian.net/browse/ATL",
        ),
        JiraProjectDTO(
            jira_project_id="10002",
            key="DES",
            name="Aurora Brand Refresh",
            description="Design sector Jira board.",
            project_type="business",
            lead_name="Claire Wijesinghe",
            jira_url="https://surge-demo.atlassian.net/browse/DES",
        ),
    ]
    monkeypatch.setattr(integrations_service, "fetch_jira_projects", lambda db: live_jira_projects)

    # Sector Manager browses live Jira catalog
    catalog_resp = client.get("/api/projects/jira-catalog", headers=tech_hdrs)
    assert catalog_resp.status_code == 200, catalog_resp.text
    catalog = catalog_resp.json()
    assert len(catalog) == 2
    assert catalog[0]["key"] == "ATL"
    assert catalog[0]["already_imported"] is False

    # Importing a project key that does NOT exist in Jira -> 404
    missing_resp = client.post(
        "/api/projects/import-jira",
        headers=tech_hdrs,
        json={"jira_project_key": "NOPE", "project_manager_id": alex_pm["user"]["id"]},
    )
    assert missing_resp.status_code == 404

    # Tech Manager imports ATL from Jira and links a GitHub repo -> immediately active
    import_resp = client.post(
        "/api/projects/import-jira",
        headers=tech_hdrs,
        json={
            "jira_project_key": "atl",
            "project_manager_id": alex_pm["user"]["id"],
            "github_repo": "surge-demo-org/atlas-api",
        },
    )
    assert import_resp.status_code == 201, import_resp.text
    imported = import_resp.json()
    assert imported["code"] == "ATL"
    assert imported["jira_project_id"] == "10001"
    assert imported["name"] == "Atlas Cloud Platform"
    assert imported["description"] == "Drawn directly from Jira Cloud."
    assert imported["jira_lead_name"] == "Sarah Chen"
    assert imported["jira_url"] == "https://surge-demo.atlassian.net/browse/ATL"
    assert imported["github_repo"] == "surge-demo-org/atlas-api"
    assert imported["status"] == "active"
    assert imported["department_code"] == "technology"
    assert imported["project_manager_name"] == "Alex Rivera"

    # Duplicate active import is blocked with 409
    dup_resp = client.post(
        "/api/projects/import-jira",
        headers=tech_hdrs,
        json={"jira_project_key": "ATL", "project_manager_id": alex_pm["user"]["id"]},
    )
    assert dup_resp.status_code == 409

    # Jira catalog now marks ATL as already_imported
    catalog_after = client.get("/api/projects/jira-catalog", headers=tech_hdrs).json()
    assert next(c for c in catalog_after if c["key"] == "ATL")["already_imported"] is True

    # Project details change in Jira -> Sync Jira pulls fresh metadata
    live_jira_projects[0] = JiraProjectDTO(
        jira_project_id="10001",
        key="ATL",
        name="Atlas Cloud Platform v2",
        description="Updated directly inside Jira.",
        project_type="software",
        lead_name="Alex Rivera",
        jira_url="https://surge-demo.atlassian.net/browse/ATL",
    )
    sync_resp = client.post(f"/api/projects/{imported['id']}/sync-jira", headers=lead_hdrs)
    assert sync_resp.status_code == 200, sync_resp.text
    assert sync_resp.json()["name"] == "Atlas Cloud Platform v2"
    assert sync_resp.json()["jira_lead_name"] == "Alex Rivera"

    # Sector Manager updates linked GitHub repo
    repo_resp = client.patch(
        f"/api/projects/{imported['id']}/github-repo",
        headers=tech_hdrs,
        json={"github_repo": "surge-demo-org/atlas-monorepo"},
    )
    assert repo_resp.status_code == 200
    assert repo_resp.json()["github_repo"] == "surge-demo-org/atlas-monorepo"

    # Assigned PM sees the active Jira-synced project
    pm_projects = client.get("/api/projects", headers=pm_hdrs)
    assert pm_projects.status_code == 200
    assert any(p["code"] == "ATL" and p["status"] == "active" for p in pm_projects.json())

    # Audit log records project.imported_from_jira
    logs = client.get("/api/security/audit-logs?event_type=project.imported_from_jira", headers=lead_hdrs)
    assert logs.status_code == 200
    assert any(l["metadata_json"].get("project_code") == "ATL" for l in logs.json())


def test_project_rbac_sector_isolation_and_archive(test_env, monkeypatch):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    design_mgr = _login(client, "design.manager@surge.global")
    hr_mgr = _login(client, "hr.manager@surge.global")
    it_mgr = _login(client, "it.manager@surge.global")
    lead = _login(client, "elena.vance@surge.global")
    nina_design_pm = _login(client, "nina.kaur@surge.global")
    daniel_tech_emp = _login(client, "daniel.okafor@surge.global")
    alex_tech_pm = _login(client, "alex.rivera@surge.global")

    tech_hdrs = _auth(tech_mgr["access_token"])
    design_hdrs = _auth(design_mgr["access_token"])

    monkeypatch.setattr(
        integrations_service,
        "fetch_jira_projects",
        lambda db: [
            JiraProjectDTO(
                jira_project_id="20001",
                key="NOVA",
                name="Nova Platform",
                description="Live Jira project",
                project_type="software",
                lead_name="Sarah Chen",
                jira_url="https://surge-demo.atlassian.net/browse/NOVA",
            )
        ],
    )

    # HR, IT, Leadership, PM, and Base Employee CANNOT import Jira projects -> 403
    for non_sector_mgr in (hr_mgr, it_mgr, lead, alex_tech_pm, daniel_tech_emp):
        resp = client.post(
            "/api/projects/import-jira",
            headers=_auth(non_sector_mgr["access_token"]),
            json={
                "jira_project_key": "NOVA",
                "project_manager_id": alex_tech_pm["user"]["id"],
            },
        )
        assert resp.status_code == 403

    # Base employee, HR, IT cannot view project registry -> 403
    for restricted in (hr_mgr, it_mgr, daniel_tech_emp):
        assert client.get("/api/projects", headers=_auth(restricted["access_token"])).status_code == 403

    # Tech Manager CANNOT assign a regular employee (non-PM) -> 400
    assert (
        client.post(
            "/api/projects/import-jira",
            headers=tech_hdrs,
            json={
                "jira_project_key": "NOVA",
                "project_manager_id": daniel_tech_emp["user"]["id"],
            },
        ).status_code
        == 400
    )

    # Tech Manager CANNOT assign a Design sector PM -> 403
    assert (
        client.post(
            "/api/projects/import-jira",
            headers=tech_hdrs,
            json={
                "jira_project_key": "NOVA",
                "project_manager_id": nina_design_pm["user"]["id"],
            },
        ).status_code
        == 403
    )

    # Tech Manager CANNOT query Design sector projects -> 403
    assert client.get("/api/projects?department_code=design", headers=tech_hdrs).status_code == 403

    # Tech Manager imports NOVA -> active
    imported = client.post(
        "/api/projects/import-jira",
        headers=tech_hdrs,
        json={"jira_project_key": "NOVA", "project_manager_id": alex_tech_pm["user"]["id"]},
    )
    assert imported.status_code == 201
    proj_id = imported.json()["id"]

    # Design Manager CANNOT archive Technology's project -> 403
    assert client.delete(f"/api/projects/{proj_id}", headers=design_hdrs).status_code == 403

    # Technology Manager CAN archive their own project
    archived = client.delete(f"/api/projects/{proj_id}", headers=tech_hdrs)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
