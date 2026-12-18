import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import create_app
from app.modules.integrations.models import OrgWorktoolConnection
from app.modules.integrations.service import (
    JiraProjectDTO,
    JiraSpaceMemberDTO,
    integrations_service,
)
from app.seed import seed_surge_organization
from tests.google_auth_helpers import (
    IT_MANAGER_EMAIL,
    configure_test_google_oauth,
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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_it_only_worktool_connections_encryption_and_public_status(test_env):
    client, SessionFactory = test_env
    it = _login(client, IT_MANAGER_EMAIL)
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
        # Non-IT roles CAN view safe non-secret public status (all 3 start cleanly disconnected)
        pub = client.get("/api/integrations/org/status", headers=hdrs)
        assert pub.status_code == 200
        assert len(pub.json()) == 3
        assert all(item["status"] == "disconnected" for item in pub.json())

    # IT connects company Google Calendar -> secrets encrypted at rest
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


def test_manager_assign_employees_and_pm_to_it_resource_access_workflow(test_env, monkeypatch):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")
    nina_pm = _login(client, "nina.kaur@surge.global")
    it_mgr = _login(client, IT_MANAGER_EMAIL)
    hr_mgr = _login(client, "hr.manager@surge.global")
    daniel = _login(client, "daniel.okafor@surge.global")
    liam = _login(client, "liam.perera@surge.global")
    lead = _login(client, "elena.vance@surge.global")

    tech_hdrs = _auth(tech_mgr["access_token"])
    alex_hdrs = _auth(alex_pm["access_token"])
    nina_hdrs = _auth(nina_pm["access_token"])
    it_hdrs = _auth(it_mgr["access_token"])
    hr_hdrs = _auth(hr_mgr["access_token"])
    daniel_hdrs = _auth(daniel["access_token"])

    # IT connects Jira Cloud first so Tech Manager can import a real Jira project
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

    monkeypatch.setattr(
        integrations_service,
        "fetch_jira_projects",
        lambda db: [
            JiraProjectDTO(
                jira_project_id="10099",
                key="ATLAS",
                name="ATLAS Cloud Platform Modernization",
                description="Core API modernization synced from Jira.",
                project_type="software",
                lead_name="Sarah Chen",
                jira_url="https://surgeglobal.atlassian.net/browse/ATLAS",
                matched_github_repo="surge-org/atlas-api",
                members=(
                    JiraSpaceMemberDTO(
                        email="alex.rivera@surge.global",
                        display_name="Alex Rivera",
                        jira_role="Administrator",
                    ),
                    JiraSpaceMemberDTO(
                        email="daniel.okafor@surge.global",
                        display_name="Daniel Okafor",
                        jira_role="Developer",
                    ),
                ),
            )
        ],
    )

    # Sync from Jira -> auto-detects Sector (Technology), PM (Alex Rivera), team members (Alex & Daniel), and GitHub repo!
    sync_resp = client.post("/api/projects/auto-sync-jira", headers=tech_hdrs)
    assert sync_resp.status_code == 200, sync_resp.text
    assert sync_resp.json()["imported_count"] == 1
    atlas = sync_resp.json()["projects"][0]
    assert atlas["code"] == "ATLAS"
    assert atlas["project_manager_email"] == "alex.rivera@surge.global"
    assert atlas["pm_detected"] is True
    assert atlas["github_repo"] == "surge-org/atlas-api"
    assert atlas["member_count"] == 3  # Alex Rivera (PM), Daniel Okafor (Dev), Sarah Chen (Jira Lead)

    # 1. Manual team & PM assignment is disabled in Surge (managed in Jira) -> 403 for all roles
    for actor_hdrs in (tech_hdrs, alex_hdrs, hr_hdrs, it_hdrs, daniel_hdrs):
        assert (
            client.post(
                f"/api/projects/{atlas['id']}/members",
                headers=actor_hdrs,
                json={"user_id": liam["user"]["id"], "role_on_project": "Manual"},
            ).status_code
            == 403
        )
    assert (
        client.patch(
            f"/api/projects/{atlas['id']}/pm",
            headers=tech_hdrs,
            json={"project_manager_id": alex_pm["user"]["id"], "reason": "Manual PM change"},
        ).status_code
        == 403
    )

    # Daniel sees his Jira-synced project via /my-assignments (while /api/projects stays 403)
    my_projs = client.get("/api/projects/my-assignments", headers=daniel_hdrs)
    assert my_projs.status_code == 200
    assert any(p["code"] == "ATLAS" for p in my_projs.json())

    # While Liam is NOT in the Jira space team, PM CANNOT request resource access for Liam -> 400
    assert (
        client.post(
            f"/api/projects/{atlas['id']}/resource-requests",
            headers=alex_hdrs,
            json={
                "target_user_id": liam["user"]["id"],
                "provider": "jira",
                "resource_identifier": "ATLAS",
                "access_level": "write",
                "justification": "Not a Jira space member",
            },
        ).status_code
        == 400
    )

    # 2. PM -> IT: Request & Grant Project Resource Access
    # Requesting disconnected GitHub -> 400 until IT connects GitHub
    assert (
        client.post(
            f"/api/projects/{atlas['id']}/resource-requests",
            headers=alex_hdrs,
            json={
                "target_user_id": daniel["user"]["id"],
                "provider": "github",
                "resource_identifier": "surge-org/atlas-api",
                "access_level": "write",
                "justification": "Needs repo push access",
            },
        ).status_code
        == 400
    )

    # Non-assigned PM (Nina), Tech Manager, HR, IT cannot submit resource access requests on ATLAS -> 403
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


def test_jira_auto_sync_with_atlassian_team_and_github_repo_match(test_env, monkeypatch):
    client, _ = test_env
    tech_mgr = _login(client, "tech.manager@surge.global")
    lead = _login(client, "elena.vance@surge.global")
    it_mgr = _login(client, IT_MANAGER_EMAIL)

    tech_hdrs = _auth(tech_mgr["access_token"])
    lead_hdrs = _auth(lead["access_token"])
    it_hdrs = _auth(it_mgr["access_token"])

    assert (
        client.put(
            "/api/integrations/org/jira",
            headers=it_hdrs,
            json={
                "base_url": "https://surgeglobal.atlassian.net",
                "account_email": "it-admin@surge.global",
                "api_token": "jira-token-1234",
            },
        ).status_code
        == 200
    )

    monkeypatch.setattr(
        integrations_service,
        "fetch_jira_projects",
        lambda db: [
            JiraProjectDTO(
                jira_project_id="20001",
                key="NOVA",
                name="Nova",
                description="Technology flagship project",
                project_type="software",
                lead_name="Alex Rivera",
                lead_email="alex.rivera@surge.global",
                jira_url="https://surgeglobal.atlassian.net/browse/NOVA",
                atlassian_team_name="Surge Technology Team",
                inferred_sector_code="technology",
                matched_github_repo="Surge-Global-PPPM/Nova",
            ),
            JiraProjectDTO(
                jira_project_id="20002",
                key="MISC",
                name="Unassigned Sandbox",
                description="No team yet",
                project_type="software",
                lead_name="Unknown",
                jira_url="https://surgeglobal.atlassian.net/browse/MISC",
                atlassian_team_name="",
                inferred_sector_code="",
                matched_github_repo="",
            ),
        ],
    )

    sync_resp = client.post("/api/projects/auto-sync-jira", headers=tech_hdrs)
    assert sync_resp.status_code == 200, sync_resp.text
    body = sync_resp.json()
    assert body["imported_count"] == 1
    assert body["unmatched_keys"] == ["MISC"]
    assert body["projects"][0]["code"] == "NOVA"
    assert body["projects"][0]["department_code"] == "technology"
    assert body["projects"][0]["project_manager_email"] == "alex.rivera@surge.global"
    assert body["projects"][0]["github_repo"] == "Surge-Global-PPPM/Nova"
    assert body["projects"][0]["atlassian_team_name"] == "Surge Technology Team"

    # Re-running sync updates existing project instead of duplicating
    resync = client.post("/api/projects/auto-sync-jira", headers=lead_hdrs)
    assert resync.status_code == 200
    assert resync.json()["imported_count"] == 0
    assert resync.json()["updated_count"] == 1


def test_employee_google_surge_calendar_oauth_and_activity_preview(
    test_env, monkeypatch
):
    from urllib.parse import parse_qs, urlparse
    import httpx
    from app.modules.integrations.models import UserCalendarConnection

    client, SessionFactory = test_env
    daniel = _login(client, "daniel.okafor@surge.global")
    daniel_hdrs = _auth(daniel["access_token"])

    cals = client.get("/api/integrations/calendars/me", headers=daniel_hdrs)
    assert cals.status_code == 200
    assert len(cals.json()) == 1
    assert cals.json()[0]["provider"] == "google_calendar"
    assert cals.json()[0]["oauth_configured"] is True

    # Start Google Calendar OAuth flow to capture valid signed state
    g_start = client.get(
        "/api/integrations/calendars/google_calendar/connect", headers=daniel_hdrs
    )
    assert g_start.status_code == 200
    g_state = parse_qs(urlparse(g_start.json()["authorization_url"]).query)["state"][0]

    class FakeResp:
        def __init__(self, status_code: int, body=None):
            self.status_code = status_code
            self._body = body if body is not None else {}

        def json(self):
            return self._body

    class FakeHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, data=None, headers=None, json=None):
            if "oauth2.googleapis.com/token" in url:
                return FakeResp(
                    200,
                    {
                        "access_token": "gcal-live-access-token",
                        "refresh_token": "gcal-live-refresh-token",
                        "expires_in": 3600,
                    },
                )
            return FakeResp(404)

        def get(self, url, params=None, headers=None):
            if "openidconnect.googleapis.com/v1/userinfo" in url:
                return FakeResp(200, {"email": "daniel.okafor@surge.global"})
            if "googleapis.com/calendar/v3/users/me/calendarList" in url:
                # Personal primary calendar MUST be ignored; ONLY 'Surge' calendar matched!
                return FakeResp(
                    200,
                    {
                        "items": [
                            {"id": "primary", "summary": "Personal Calendar"},
                            {"id": "surge-cal-123@group.calendar.google.com", "summary": "Surge"},
                        ]
                    },
                )
            if "calendars/surge-cal-123@group.calendar.google.com/events" in url:
                return FakeResp(
                    200,
                    {
                        "items": [
                            {
                                "id": "g-ev-1",
                                "summary": "Nova Sprint Planning",
                                "status": "confirmed",
                                "start": {"dateTime": "2026-12-16T09:00:00Z"},
                                "end": {"dateTime": "2026-12-16T10:30:00Z"},
                                "htmlLink": "https://calendar.google.com/event?eid=1",
                            }
                        ]
                    },
                )
            return FakeResp(404)

    monkeypatch.setattr(httpx, "Client", FakeHttpClient)

    g_cb = client.get(
        f"/api/integrations/calendars/google/callback?code=g-auth-code&state={g_state}",
        follow_redirects=False,
    )
    assert g_cb.status_code == 302
    assert "calendar_connected=google_calendar" in g_cb.headers["location"]

    # Confirm tokens are encrypted at rest and only Surge calendar was bound
    db = SessionFactory()
    try:
        rows = (
            db.query(UserCalendarConnection)
            .filter(UserCalendarConnection.user_id == daniel["user"]["id"])
            .all()
        )
        assert len(rows) == 1
        assert rows[0].surge_calendar_id == "surge-cal-123@group.calendar.google.com"
        assert rows[0].access_token_encrypted != "gcal-live-access-token"
    finally:
        db.close()

    # Activity preview pulls ONLY events from 'Surge' Google Calendar
    preview = client.get(
        "/api/integrations/activity-preview?start_date=2026-12-14&end_date=2026-12-20",
        headers=daniel_hdrs,
    )
    assert preview.status_code == 200, preview.text
    pdata = preview.json()
    assert pdata["suggestions_enabled"] is True
    assert len(pdata["logs"]) == 1
    assert pdata["logs"][0]["title"] == "Nova Sprint Planning"
    assert pdata["logs"][0]["duration_minutes"] == 90

    # Turning off calendar_enabled immediately stops pulling calendar events
    client.put(
        "/api/auth/me/privacy",
        headers=daniel_hdrs,
        json={"calendar_enabled": False},
    )
    preview_off = client.get(
        "/api/integrations/activity-preview?start_date=2026-12-14&end_date=2026-12-20",
        headers=daniel_hdrs,
    )
    assert preview_off.status_code == 200
    assert preview_off.json()["logs"] == []
