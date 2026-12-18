from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import create_app
from app.modules.integrations.contracts import ActivityFetchResult, RawActivityLogDTO
from app.modules.integrations.models import ConnectionStatus, UserCalendarConnection, WorktoolProvider
from app.modules.integrations.service import (
    JiraProjectDTO,
    JiraSpaceMemberDTO,
    integrations_service,
)
from app.modules.timesheets import service as timesheet_service_mod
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


def _seed_two_synced_projects(client: TestClient, monkeypatch) -> tuple[dict, dict]:
    it_mgr = _login(client, IT_MANAGER_EMAIL)
    lead = _login(client, "elena.vance@surge.global")
    it_hdrs = _auth(it_mgr["access_token"])
    lead_hdrs = _auth(lead["access_token"])

    assert (
        client.put(
            "/api/integrations/org/jira",
            headers=it_hdrs,
            json={
                "base_url": "https://surgeglobal.atlassian.net",
                "account_email": "it-admin@surge.global",
                "api_token": "jira-token-test",
            },
        ).status_code
        == 200
    )

    monkeypatch.setattr(
        integrations_service,
        "fetch_jira_projects",
        lambda db: [
            JiraProjectDTO(
                jira_project_id="30001",
                key="NOVA",
                name="Nova Platform",
                description="Tech project A",
                project_type="software",
                lead_name="Alex Rivera",
                jira_url="https://surgeglobal.atlassian.net/browse/NOVA",
                atlassian_team_name="Technology Team",
                inferred_sector_code="technology",
                matched_github_repo="Surge-Global-PPPM/Nova",
                members=(
                    JiraSpaceMemberDTO(email="alex.rivera@surge.global", display_name="Alex Rivera"),
                    JiraSpaceMemberDTO(email="daniel.okafor@surge.global", display_name="Daniel Okafor"),
                ),
            ),
            JiraProjectDTO(
                jira_project_id="30002",
                key="ORBIT",
                name="Orbit Experience",
                description="Design project B",
                project_type="software",
                lead_name="Nina Kaur",
                jira_url="https://surgeglobal.atlassian.net/browse/ORBIT",
                atlassian_team_name="Design Team",
                inferred_sector_code="design",
                matched_github_repo="Surge-Global-PPPM/orbit-app",
                members=(
                    JiraSpaceMemberDTO(email="nina.kaur@surge.global", display_name="Nina Kaur"),
                    JiraSpaceMemberDTO(email="daniel.okafor@surge.global", display_name="Daniel Okafor"),
                ),
            ),
        ],
    )

    sync = client.post("/api/projects/auto-sync-jira", headers=lead_hdrs)
    assert sync.status_code == 200, sync.text
    projs = {p["code"]: p for p in sync.json()["projects"]}
    return projs["NOVA"], projs["ORBIT"]


def test_cross_referenced_jira_github_grouping_and_completed_only_calendar(test_env, monkeypatch):
    client, _ = test_env
    nova, orbit = _seed_two_synced_projects(client, monkeypatch)

    daniel = _login(client, "daniel.okafor@surge.global")
    daniel_hdrs = _auth(daniel["access_token"])

    # Mock raw logs across Jira, GitHub, and completed Surge Calendar:
    # 1) 4 consecutive logs for NOVA-12 spaced <= 4 minutes apart (09:00, 09:03, 09:06, 09:09)
    #    -> MUST collapse into ONE singular entry!
    # 2) Another NOVA-12 log 6 minutes later (09:15, exceeding the 4-min max interval)
    #    -> MUST start a separate CONTINUATION entry for NOVA-12!
    # 3) A different task log 5 minutes after that (09:20, exceeding 4-min interval, new task NOVA-15)
    #    -> MUST start a separate NEW task entry (not labeled Continuation)!
    mock_logs = [
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-12:1",
            title="[NOVA-12] Build SSO token refresh",
            project_hint="NOVA",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc),
            metadata={"issue_key": "NOVA-12", "kind": "changelog"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:commit:1",
            title="Nova: NOVA-12 implement refresh rotation",
            project_hint="Surge-Global-PPPM/Nova",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 3, tzinfo=timezone.utc),
            metadata={"kind": "commit"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:pr:4",
            title="PR #4: NOVA-12 add rotation tests",
            project_hint="Surge-Global-PPPM/Nova",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 6, tzinfo=timezone.utc),
            metadata={"kind": "pull_request"},
        ),
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-12:2",
            title="[NOVA-12] Build SSO token refresh",
            project_hint="NOVA",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 9, tzinfo=timezone.utc),
            metadata={"issue_key": "NOVA-12", "kind": "changelog"},
        ),
        # Exceeds 4-minute max interval (6 min after 09:09) -> Session 2 of NOVA-12 (09:15 -> 09:18 = 3m)
        RawActivityLogDTO(
            provider="github",
            external_id="gh:commit:2",
            title="Nova: NOVA-12 handle expired token edge case",
            project_hint="Surge-Global-PPPM/Nova",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 15, tzinfo=timezone.utc),
            metadata={"kind": "commit"},
        ),
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-12:3",
            title="[NOVA-12] Build SSO token refresh",
            project_hint="NOVA",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 18, tzinfo=timezone.utc),
            metadata={"issue_key": "NOVA-12", "kind": "changelog"},
        ),
        # Exceeds 4-minute max interval (5 min after 09:18) -> brand new task NOVA-15
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-15:1",
            title="[NOVA-15] Configure webhook retry policy",
            project_hint="NOVA",
            activity_date=date(2026, 12, 15),
            started_at=datetime(2026, 12, 15, 9, 23, tzinfo=timezone.utc),
            metadata={"issue_key": "NOVA-15", "kind": "changelog"},
        ),
        RawActivityLogDTO(
            provider="google_calendar",
            external_id="gcal:ev-completed",
            title="Nova Platform Sprint Review",
            project_hint="",
            activity_date=date(2026, 12, 16),
            started_at=datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc),
            ended_at=datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc),
            duration_minutes=60,
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:commit:orbit-1",
            title="orbit-app: update header navigation styles",
            project_hint="Surge-Global-PPPM/orbit-app",
            activity_date=date(2026, 12, 17),
            started_at=datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc),
            metadata={"kind": "commit"},
        ),
    ]

    monkeypatch.setattr(
        timesheet_service_mod.integrations_contract,
        "fetch_user_activity_logs",
        lambda db, **kwargs: ActivityFetchResult(
            suggestions_enabled=True,
            enabled_sources=["jira", "github", "google_calendar"],
            logs=mock_logs,
            warnings=[],
        ),
    )

    resp = client.get("/api/timesheets/my?week_start=2026-12-14", headers=daniel_hdrs)
    assert resp.status_code == 200, resp.text
    ts = resp.json()
    assert ts["status"] == "draft"
    assert ts["suggestions_enabled"] is True

    # NOVA-12 on 2026-12-15 MUST be ONE single daily entry summing ONLY its active sessions
    # (Session 1: 09:00->09:09 = 9m, Session 2: 09:15->09:18 = 3m; 6m break excluded -> 12m = 0.2h),
    # while preserving the 2 distinct 4-minute sessions inside `evidence_json`!
    nova_task_entries = [e for e in ts["entries"] if e["task_key"] == "NOVA-12"]
    assert len(nova_task_entries) == 1
    e0 = nova_task_entries[0]
    assert e0["project_id"] == nova["id"]
    assert e0["source"] == "jira_github"
    assert e0["hours"] == 0.2  # 9m + 3m = 12m (0.20h); 6m break (>4m) excluded!
    assert len(e0["evidence_json"]) == 6
    session_indices = [ev["session_index"] for ev in e0["evidence_json"]]
    assert session_indices == [1, 1, 1, 1, 2, 2]
    assert all(ev["session_count"] == 2 for ev in e0["evidence_json"])

    # NOVA-15 (separate task) -> separate entry
    nova15_entries = [e for e in ts["entries"] if e["task_key"] == "NOVA-15"]
    assert len(nova15_entries) == 1
    assert nova15_entries[0]["hours"] == 0.01

    # Completed Surge Calendar event auto-matched to Nova Platform (1.0h)
    cal_entries = [e for e in ts["entries"] if e["source"] == "google_calendar"]
    assert len(cal_entries) == 1
    assert cal_entries[0]["project_id"] == nova["id"]
    assert cal_entries[0]["hours"] == 1.0

    # Orbit commit grouped under ORBIT project
    orbit_entries = [e for e in ts["entries"] if e["project_id"] == orbit["id"]]
    assert len(orbit_entries) == 1
    assert orbit_entries[0]["source"] == "github"

    # Employee edits the suggested entry -> user_edited=True survives refresh!
    edited = client.patch(
        f"/api/timesheets/{ts['id']}/entries/{e0['id']}",
        headers=daniel_hdrs,
        json={"hours": 4.5, "notes": "Included extra debugging"},
    )
    assert edited.status_code == 200
    edited_e0 = next(e for e in edited.json()["entries"] if e["id"] == e0["id"])
    assert edited_e0["hours"] == 4.5
    assert edited_e0["user_edited"] is True

    # Turning off suggestions removes untouched suggestions but keeps edited/manual entries
    assert (
        client.put(
            "/api/auth/me/privacy",
            headers=daniel_hdrs,
            json={"timesheet_suggestions_enabled": False},
        ).status_code
        == 200
    )
    refreshed = client.post(
        f"/api/timesheets/{ts['id']}/refresh-suggestions", headers=daniel_hdrs
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["suggestions_enabled"] is False
    remaining_ids = {e["id"] for e in refreshed.json()["entries"]}
    assert e0["id"] in remaining_ids  # user-edited entry preserved!
    assert len(remaining_ids) == 1


def test_completed_only_google_surge_calendar_events_filter(test_env, monkeypatch):
    import httpx
    from app.core.security import encrypt_secret
    from app.modules.integrations.activity_fetcher import fetch_user_activity_logs

    client, SessionFactory = test_env
    daniel = _login(client, "daniel.okafor@surge.global")

    now = datetime.now(timezone.utc)
    past_start = (now - timedelta(hours=3)).isoformat()
    past_end = (now - timedelta(hours=2)).isoformat()
    future_start = (now + timedelta(hours=1)).isoformat()
    future_end = (now + timedelta(hours=2)).isoformat()

    db = SessionFactory()
    try:
        db.add(
            UserCalendarConnection(
                user_id=daniel["user"]["id"],
                provider=WorktoolProvider.GOOGLE_CALENDAR.value,
                status=ConnectionStatus.CONNECTED.value,
                account_email="daniel.okafor@surge.global",
                surge_calendar_id="surge-cal@group.calendar.google.com",
                surge_calendar_name="Surge",
                surge_calendar_ids_json=["surge-cal@group.calendar.google.com"],
                access_token_encrypted=encrypt_secret("live-token"),
                token_expires_at=now + timedelta(hours=1),
            )
        )
        db.commit()

        class FakeResp:
            status_code = 200

            def json(self):
                return {
                    "items": [
                        {
                            "id": "past-1",
                            "summary": "Completed Surge Standup",
                            "status": "confirmed",
                            "start": {"dateTime": past_start},
                            "end": {"dateTime": past_end},
                        },
                        {
                            "id": "future-1",
                            "summary": "Upcoming Surge Demo",
                            "status": "confirmed",
                            "start": {"dateTime": future_start},
                            "end": {"dateTime": future_end},
                        },
                    ]
                }

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, *args, **kwargs):
                return FakeResp()

        monkeypatch.setattr(httpx, "Client", FakeClient)
        res = fetch_user_activity_logs(
            db,
            user_id=daniel["user"]["id"],
            start_date=(now - timedelta(days=1)).date(),
            end_date=(now + timedelta(days=1)).date(),
        )
        titles = [l.title for l in res.logs]
        assert "Completed Surge Standup" in titles
        assert "Upcoming Surge Demo" not in titles
    finally:
        db.close()


def test_validation_loop_multi_project_split_approvals_and_manager_to_leadership(
    test_env, monkeypatch
):
    client, _ = test_env
    nova, orbit = _seed_two_synced_projects(client, monkeypatch)

    daniel = _login(client, "daniel.okafor@surge.global")
    alex_pm = _login(client, "alex.rivera@surge.global")
    nina_pm = _login(client, "nina.kaur@surge.global")
    tech_mgr = _login(client, "tech.manager@surge.global")
    lead = _login(client, "elena.vance@surge.global")

    daniel_hdrs = _auth(daniel["access_token"])
    alex_hdrs = _auth(alex_pm["access_token"])
    nina_hdrs = _auth(nina_pm["access_token"])
    tech_hdrs = _auth(tech_mgr["access_token"])
    lead_hdrs = _auth(lead["access_token"])

    # Capabilities: Base Employee CANNOT approve; PM, Manager, Leadership CAN
    assert daniel["user"]["capabilities"]["can_approve_timesheets"] is False
    assert alex_pm["user"]["capabilities"]["can_approve_timesheets"] is True
    assert tech_mgr["user"]["capabilities"]["can_approve_timesheets"] is True
    assert lead["user"]["capabilities"]["can_approve_timesheets"] is True

    # Base employee gets 403 on approvals queue
    assert client.get("/api/timesheets/approvals", headers=daniel_hdrs).status_code == 403

    # Disable suggestions for deterministic manual entry test
    client.put(
        "/api/auth/me/privacy",
        headers=daniel_hdrs,
        json={"timesheet_suggestions_enabled": False},
    )

    ts = client.get("/api/timesheets/my?week_start=2026-12-14", headers=daniel_hdrs).json()
    ts_id = ts["id"]

    # Add entries across Project A (NOVA), Project B (ORBIT), Internal work, plus 1 INVALID entry (0h)
    client.post(
        f"/api/timesheets/{ts_id}/entries",
        headers=daniel_hdrs,
        json={
            "entry_date": "2026-12-15",
            "project_id": nova["id"],
            "title": "Nova API implementation",
            "hours": 8.0,
        },
    )
    client.post(
        f"/api/timesheets/{ts_id}/entries",
        headers=daniel_hdrs,
        json={
            "entry_date": "2026-12-16",
            "project_id": orbit["id"],
            "title": "Orbit UI review",
            "hours": 4.0,
        },
    )
    client.post(
        f"/api/timesheets/{ts_id}/entries",
        headers=daniel_hdrs,
        json={
            "entry_date": "2026-12-17",
            "project_id": None,
            "title": "Internal engineering guild workshop",
            "hours": 2.0,
        },
    )
    bad_ts = client.post(
        f"/api/timesheets/{ts_id}/entries",
        headers=daniel_hdrs,
        json={
            "entry_date": "2026-12-18",
            "project_id": orbit["id"],
            "title": "Broken zero hour entry",
            "hours": 0.0,
        },
    ).json()
    bad_entry_id = next(e["id"] for e in bad_ts["entries"] if e["hours"] == 0.0)

    # Validation loop: submit MUST fail with 422 and highlight the exact invalid entry ID
    bad_submit = client.post(f"/api/timesheets/{ts_id}/submit", headers=daniel_hdrs)
    assert bad_submit.status_code == 422
    detail = bad_submit.json()["detail"]
    assert bad_entry_id in detail["entry_errors"]

    # Delete the invalid entry and resubmit -> splits into 3 separate approval slices!
    client.delete(f"/api/timesheets/{ts_id}/entries/{bad_entry_id}", headers=daniel_hdrs)
    submitted = client.post(f"/api/timesheets/{ts_id}/submit", headers=daniel_hdrs)
    assert submitted.status_code == 200, submitted.text
    sub_body = submitted.json()
    assert sub_body["status"] == "submitted"
    assert len(sub_body["slices"]) == 3

    # 1. Alex (PM of NOVA) sees ONLY Project NOVA entries (8h) — never ORBIT or Internal!
    alex_queue = client.get("/api/timesheets/approvals?status=pending", headers=alex_hdrs).json()
    assert len(alex_queue) == 1
    assert alex_queue[0]["project_code"] == "NOVA"
    assert alex_queue[0]["total_hours"] == 8.0
    assert all(e["project_code"] == "NOVA" for e in alex_queue[0]["entries"])

    # 2. Nina (PM of ORBIT) sees ONLY Project ORBIT entries (4h) — never NOVA or Internal!
    nina_queue = client.get("/api/timesheets/approvals?status=pending", headers=nina_hdrs).json()
    assert len(nina_queue) == 1
    assert nina_queue[0]["project_code"] == "ORBIT"
    assert nina_queue[0]["total_hours"] == 4.0

    # 3. Sarah (Tech Manager) sees ONLY Daniel's Internal entries (2h)!
    sarah_queue = client.get("/api/timesheets/approvals?status=pending", headers=tech_hdrs).json()
    assert len(sarah_queue) == 1
    assert sarah_queue[0]["scope_type"] == "internal"
    assert sarah_queue[0]["total_hours"] == 2.0

    # Cross-PM approval blocked (Alex CANNOT approve Nina's ORBIT slice -> 403)
    assert (
        client.post(
            f"/api/timesheets/approvals/{nina_queue[0]['id']}/decision",
            headers=alex_hdrs,
            json={"decision": "approve"},
        ).status_code
        == 403
    )

    # Alex approves NOVA slice; Nina rejects ORBIT slice -> timesheet becomes changes_requested
    assert (
        client.post(
            f"/api/timesheets/approvals/{alex_queue[0]['id']}/decision",
            headers=alex_hdrs,
            json={"decision": "approve"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/timesheets/approvals/{nina_queue[0]['id']}/decision",
            headers=nina_hdrs,
            json={"decision": "reject", "note": "Please split Orbit hours by task"},
        ).status_code
        == 200
    )

    after_reject = client.get("/api/timesheets/my?week_start=2026-12-14", headers=daniel_hdrs).json()
    assert after_reject["status"] == "changes_requested"
    # NOVA entry is locked (approved), ORBIT entry is unlocked (rejected) so Daniel can fix & resubmit!
    nova_entry = next(e for e in after_reject["entries"] if e["project_code"] == "NOVA")
    orbit_entry = next(e for e in after_reject["entries"] if e["project_code"] == "ORBIT")
    assert nova_entry["locked"] is True
    assert orbit_entry["locked"] is False

    # Daniel updates ORBIT entry and resubmits -> ONLY ORBIT slice goes back to Nina!
    client.patch(
        f"/api/timesheets/{ts_id}/entries/{orbit_entry['id']}",
        headers=daniel_hdrs,
        json={"hours": 3.5, "notes": "Updated per Nina's feedback"},
    )
    resub = client.post(f"/api/timesheets/{ts_id}/submit", headers=daniel_hdrs)
    assert resub.status_code == 200
    assert resub.json()["status"] == "partially_approved"

    # Nina approves resubmitted ORBIT slice & Sarah approves Internal slice -> FULLY APPROVED!
    nina_queue2 = client.get("/api/timesheets/approvals?status=pending", headers=nina_hdrs).json()
    assert len(nina_queue2) == 1
    assert nina_queue2[0]["total_hours"] == 3.5
    assert (
        client.post(
            f"/api/timesheets/approvals/{nina_queue2[0]['id']}/decision",
            headers=nina_hdrs,
            json={"decision": "approve"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/timesheets/approvals/{sarah_queue[0]['id']}/decision",
            headers=tech_hdrs,
            json={"decision": "approve"},
        ).status_code
        == 200
    )

    final_daniel = client.get("/api/timesheets/my?week_start=2026-12-14", headers=daniel_hdrs).json()
    assert final_daniel["status"] == "approved"

    # 4. Sector Manager (Sarah Chen) submits her own timesheet -> routed STRAIGHT TO LEADERSHIP!
    client.put(
        "/api/auth/me/privacy",
        headers=tech_hdrs,
        json={"timesheet_suggestions_enabled": False},
    )
    mgr_ts = client.get("/api/timesheets/my?week_start=2026-12-14", headers=tech_hdrs).json()
    client.post(
        f"/api/timesheets/{mgr_ts['id']}/entries",
        headers=tech_hdrs,
        json={
            "entry_date": "2026-12-15",
            "project_id": None,
            "title": "Technology Sector Q4 delivery planning",
            "hours": 6.0,
        },
    )
    mgr_sub = client.post(f"/api/timesheets/{mgr_ts['id']}/submit", headers=tech_hdrs)
    assert mgr_sub.status_code == 200
    assert mgr_sub.json()["slices"][0]["approver_role"] == "leadership"

    lead_queue = client.get("/api/timesheets/approvals?status=pending", headers=lead_hdrs).json()
    assert any(sl["employee_email"] == "tech.manager@surge.global" for sl in lead_queue)
    sarah_slice = next(sl for sl in lead_queue if sl["employee_email"] == "tech.manager@surge.global")
    assert (
        client.post(
            f"/api/timesheets/approvals/{sarah_slice['id']}/decision",
            headers=lead_hdrs,
            json={"decision": "approve"},
        ).status_code
        == 200
    )
