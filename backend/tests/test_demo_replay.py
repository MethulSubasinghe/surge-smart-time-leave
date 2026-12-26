"""Phase 6: demo world seed and backup replay (US32, TC-26)."""

from datetime import timedelta

import pytest
from conftest import _auth, _login

from app.core.config import get_settings
from app.demo.replay import current_week_start, run
from app.modules.identity.models import User
from app.modules.integrations.models import ActivityLog, DiscardedEventCount, WebhookDelivery
from app.modules.projects.models import ExternalIdentity, Project, ProjectMembership, ProjectResource
from app.seed import seed_demo_world, seed_surge_organization

# Test-only values, never real secrets.
GH_SECRET = "test-only-github-secret"
JIRA_SECRET = "test-only-jira-secret"
SECRETS = {"github_secret": GH_SECRET, "jira_secret": JIRA_SECRET}
DEMO_TABLES = (Project, ProjectMembership, ProjectResource, ExternalIdentity)


def _counts(SessionLocal, models) -> dict:
    db = SessionLocal()
    try:
        return {m.__name__: db.query(m).count() for m in models}
    finally:
        db.close()


@pytest.fixture()
def demo(test_env, monkeypatch):
    client, SessionLocal = test_env
    monkeypatch.setattr(get_settings(), "github_webhook_secret", GH_SECRET)
    monkeypatch.setattr(get_settings(), "jira_webhook_secret", JIRA_SECRET)
    db = SessionLocal()
    seed_demo_world(db)
    db.close()
    return client, SessionLocal


def test_seed_demo_world_is_idempotent(demo):
    _, SessionLocal = demo
    before = _counts(SessionLocal, DEMO_TABLES)
    db = SessionLocal()
    try:
        seed_surge_organization(db)
        seed_demo_world(db)
        codes = {p.code: p.id for p in db.query(Project).all()}
        assert {"TECH-NOVA", "TECH-ORBIT", "DES-LUMEN", "ROB-ROVER", "DES-AURORA"} <= set(codes)
        assert "TECH-ATLAS" not in codes
        shared = {r.project_id for r in db.query(ProjectResource).filter_by(ref="surge-global-pppm/shared-ui")}
        assert shared == {codes["TECH-NOVA"], codes["TECH-ORBIT"]}
        maya = db.query(User).filter_by(email="maya.fernando@surge.global").one()
        assert {m.project_id for m in db.query(ProjectMembership).filter_by(user_id=maya.id)} == {
            codes["TECH-NOVA"],
            codes["TECH-ORBIT"],
        }
        # Daniel joins Nova live in the demo script, so he has no seeded membership or tool account.
        daniel = db.query(User).filter_by(email="daniel.okafor@surge.global").one()
        assert db.query(ProjectMembership).filter_by(user_id=daniel.id).count() == 0
        assert db.query(ExternalIdentity).filter_by(user_id=daniel.id).count() == 0
    finally:
        db.close()
    assert _counts(SessionLocal, DEMO_TABLES) == before


def test_replay_twice_adds_nothing_tc26(demo):
    client, SessionLocal = demo
    week = current_week_start()
    tables = (ActivityLog, WebhookDelivery, DiscardedEventCount)

    first = run(client, week, **SECRETS)
    assert first["github ok"] == 14 and first["jira ok"] == 14, first
    assert first["calendar imported"] == 5 and first["calendar skipped_declined"] == 1, first
    after_first = _counts(SessionLocal, tables)
    assert after_first["DiscardedEventCount"] == 0  # every fixture actor is a seeded tool account

    second = run(client, week, **SECRETS)
    assert second.get("github ok", 0) == 0 and second.get("jira ok", 0) == 0, second
    assert second["github duplicate"] == 14 and second["jira duplicate"] == 14
    assert "calendar imported" not in second
    assert _counts(SessionLocal, tables) == after_first

    db = SessionLocal()
    try:
        rows = db.query(ActivityLog).all()
        nova = db.query(Project).filter_by(code="TECH-NOVA").one().id
        maya = db.query(User).filter_by(email="maya.fernando@surge.global").one().id
    finally:
        db.close()
    by_ref = lambda ref: {r.match_status for r in rows if r.resource_ref == ref}
    assert by_ref("surge-global-pppm/shared-ui") == {"ambiguous"}
    assert by_ref("surge-global-pppm/sandbox-experiments") == {"needs_project"}
    call = next(r for r in rows if r.detail == "NOVA client call")
    assert (call.user_id, call.project_id, call.match_status, call.response) == (maya, nova, "matched", "accepted")
    assert not any(r.detail == "Orbit planning" for r in rows)  # declined
    tuesday = [r for r in rows if r.user_id == maya and r.source == "github" and r.occurred_at.weekday() == 1]
    assert len(tuesday) == 5 and {r.project_id for r in tuesday} == {nova}
    # Every replayed row is recognisable by external id, PR / review rows (int ids) included (US32-02).
    assert all(":demo-" in r.external_event_id for r in rows)
    # Maya's own evidence view labels every replayed item as demo data.
    hdrs = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    resp = client.get("/api/integrations/evidence", headers=hdrs, params={"week_start": week.isoformat()})
    assert resp.status_code == 200, resp.text
    evidence = resp.json()
    assert {"pull_request", "review"} <= {e["event_type"] for e in evidence}
    assert evidence and all(e["is_demo"] for e in evidence)

    # Another week replays as new events (ids depend on the week), not as duplicates.
    other = run(client, week - timedelta(days=7), **SECRETS)
    assert other["github ok"] == 14 and other["jira ok"] == 14 and other["calendar imported"] == 5


def test_replay_refuses_without_secrets_or_a_saturday(demo):
    client, SessionLocal = demo
    with pytest.raises(SystemExit, match="WEBHOOK_SECRET"):
        run(client, current_week_start(), github_secret="", jira_secret=JIRA_SECRET)
    with pytest.raises(SystemExit, match="Saturday"):
        run(client, current_week_start() + timedelta(days=1), **SECRETS)
    assert _counts(SessionLocal, (ActivityLog, WebhookDelivery)) == {"ActivityLog": 0, "WebhookDelivery": 0}


def test_replay_signature_must_match_the_server(demo):
    client, SessionLocal = demo
    # A replay signed with a different secret is rejected by the real endpoint and stops at once.
    with pytest.raises(SystemExit, match="HTTP 401"):
        run(client, current_week_start(), github_secret="not-the-server-secret", jira_secret=JIRA_SECRET)
    assert _counts(SessionLocal, (ActivityLog, WebhookDelivery)) == {"ActivityLog": 0, "WebhookDelivery": 0}
