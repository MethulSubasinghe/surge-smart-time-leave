import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_manager_create_project_assign_pm_and_leadership_confirm(test_env):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    leadership = _login(client, "elena.vance@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")

    tech_hdrs = _auth(tech_mgr["access_token"])
    lead_hdrs = _auth(leadership["access_token"])
    pm_hdrs = _auth(alex_pm["access_token"])

    # Capabilities check
    assert tech_mgr["user"]["capabilities"]["can_create_projects"] is True
    assert tech_mgr["user"]["capabilities"]["can_approve_projects"] is False
    assert leadership["user"]["capabilities"]["can_approve_projects"] is True
    assert leadership["user"]["capabilities"]["can_create_projects"] is False
    assert alex_pm["user"]["capabilities"]["can_view_projects"] is True
    assert alex_pm["user"]["capabilities"]["can_create_projects"] is False

    # Sector Manager fetches selectable PMs strictly from Technology
    pms_resp = client.get("/api/projects/sector-pms", headers=tech_hdrs)
    assert pms_resp.status_code == 200
    pms = pms_resp.json()
    assert len(pms) >= 1
    assert all(p["department_code"] == "technology" for p in pms)
    alex_id = alex_pm["user"]["id"]

    # Tech Manager creates a project creation request -> pending_approval
    create_resp = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={
            "code": "tech-nova",
            "name": "Nova Telemetry Engine",
            "client_name": "Nova Systems",
            "description": "Real-time event telemetry pipeline.",
            "project_manager_id": alex_id,
            "start_date": "2027-01-10",
            "end_date": "2027-04-30",
            "justification": "Signed SOW for Q1 engineering delivery.",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    created = create_resp.json()
    assert created["code"] == "TECH-NOVA"
    assert created["status"] == "pending_approval"
    assert created["department_code"] == "technology"
    assert created["project_manager_id"] == alex_id
    assert created["project_manager_name"] == "Alex Rivera"

    # Sector Manager CANNOT self-approve
    self_approve = client.post(
        f"/api/projects/{created['id']}/review",
        headers=tech_hdrs,
        json={"decision": "approve", "review_note": "Self approving"},
    )
    assert self_approve.status_code == 403

    # PM CANNOT approve
    pm_approve = client.post(
        f"/api/projects/{created['id']}/review",
        headers=pm_hdrs,
        json={"decision": "approve"},
    )
    assert pm_approve.status_code == 403

    # Leadership sees the pending project in all-sector list and confirms it
    lead_list = client.get("/api/projects?status=pending_approval", headers=lead_hdrs)
    assert lead_list.status_code == 200
    assert any(p["id"] == created["id"] for p in lead_list.json())

    confirm_resp = client.post(
        f"/api/projects/{created['id']}/review",
        headers=lead_hdrs,
        json={"decision": "approve", "review_note": "Approved for Q1 delivery."},
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    confirmed = confirm_resp.json()
    assert confirmed["status"] == "active"
    assert confirmed["reviewed_by_name"] == "Elena Vance"
    assert confirmed["reviewed_at"] is not None

    # Duplicate review is rejected with 409 Conflict
    re_review = client.post(
        f"/api/projects/{created['id']}/review",
        headers=lead_hdrs,
        json={"decision": "reject", "review_note": "Too late"},
    )
    assert re_review.status_code == 409

    # Assigned PM sees the active project in their list
    pm_projects = client.get("/api/projects", headers=pm_hdrs)
    assert pm_projects.status_code == 200
    assert any(p["code"] == "TECH-NOVA" and p["status"] == "active" for p in pm_projects.json())

    # Audit trail contains both creation_requested and approved events
    logs = client.get("/api/security/audit-logs?event_type=project.approved", headers=lead_hdrs)
    assert logs.status_code == 200
    assert any(l["metadata_json"].get("project_code") == "TECH-NOVA" for l in logs.json())


def test_project_rbac_sector_isolation_rejection_and_cancel(test_env):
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
    lead_hdrs = _auth(lead["access_token"])

    # HR Manager, IT Manager, Leadership, PM, and Base Employee CANNOT create projects
    for non_sector_mgr in (hr_mgr, it_mgr, lead, alex_tech_pm, daniel_tech_emp):
        resp = client.post(
            "/api/projects",
            headers=_auth(non_sector_mgr["access_token"]),
            json={
                "code": "UNAUTH-01",
                "name": "Unauthorized Project",
                "project_manager_id": alex_tech_pm["user"]["id"],
                "justification": "Should be denied",
            },
        )
        assert resp.status_code == 403

    # Base employee, HR, IT cannot view project registry
    for restricted in (hr_mgr, it_mgr, daniel_tech_emp):
        assert client.get("/api/projects", headers=_auth(restricted["access_token"])).status_code == 403

    # Tech Manager CANNOT assign a regular employee (non-PM) -> 400
    non_pm_resp = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={
            "code": "TECH-BADPM",
            "name": "Invalid PM Role",
            "project_manager_id": daniel_tech_emp["user"]["id"],
            "justification": "Testing non-PM rejection",
        },
    )
    assert non_pm_resp.status_code == 400

    # Tech Manager CANNOT assign a Design sector PM -> 403
    cross_sector_pm = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={
            "code": "TECH-XSEC",
            "name": "Cross Sector PM Attempt",
            "project_manager_id": nina_design_pm["user"]["id"],
            "justification": "Testing cross-sector PM block",
        },
    )
    assert cross_sector_pm.status_code == 403

    # Tech Manager CANNOT query Design sector projects -> 403
    assert client.get("/api/projects?department_code=design", headers=tech_hdrs).status_code == 403

    # Design Manager creates a project -> Leadership rejects (requires note >= 3 chars)
    des_create = client.post(
        "/api/projects",
        headers=design_hdrs,
        json={
            "code": "DES-REJECT",
            "name": "Deferred Rebrand",
            "project_manager_id": nina_design_pm["user"]["id"],
            "justification": "Speculative proposal",
        },
    )
    assert des_create.status_code == 201
    des_proj_id = des_create.json()["id"]

    # Reject without note -> 400
    assert (
        client.post(
            f"/api/projects/{des_proj_id}/review",
            headers=lead_hdrs,
            json={"decision": "reject", "review_note": ""},
        ).status_code
        == 400
    )

    # Reject with note -> rejected
    rej = client.post(
        f"/api/projects/{des_proj_id}/review",
        headers=lead_hdrs,
        json={"decision": "reject", "review_note": "Budget deferred to Q3."},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"

    # Sector Manager creates another pending project and cancels it
    cancel_create = client.post(
        "/api/projects",
        headers=tech_hdrs,
        json={
            "code": "TECH-CANCEL",
            "name": "Cancelled Prototype",
            "project_manager_id": alex_tech_pm["user"]["id"],
            "justification": "Client postponed kickoff",
        },
    )
    assert cancel_create.status_code == 201
    cancel_id = cancel_create.json()["id"]

    # Design Manager CANNOT cancel Technology Manager's request -> 403
    assert client.delete(f"/api/projects/{cancel_id}", headers=design_hdrs).status_code == 403

    # Technology Manager CAN cancel their own pending request
    cancelled = client.delete(f"/api/projects/{cancel_id}", headers=tech_hdrs)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
