"""
Phase 4: signed GitHub / Jira webhooks, matching and evidence views (US15, US17).

Identities, memberships and resources are inserted directly through SessionLocal + models
(memberships must start before the event dates, and the ambiguous case needs a second active
Technology project, which the Phase 2/3 HTTP flow cannot back-date).
"""

import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta, timezone

import pytest
from conftest import _auth, _login

from app.core.config import get_settings
from app.core.dates import BUSINESS_TZ, business_date, business_today
from app.modules.identity.models import DepartmentCode, User
from app.modules.integrations.models import ActivityLog, DiscardedEventCount, WebhookDelivery
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.schemas import DayPresenceOut, EvidencePresenceOut, ProjectPresenceOut
from app.modules.integrations.service import github_signature_ok, jira_signature_ok
from app.modules.projects.models import (
    ExternalIdentity,
    Project,
    ProjectMembership,
    ProjectResource,
    ProjectStatus,
)

# Test-only values, never real secrets.
GH_SECRET = "test-only-github-secret"
JIRA_SECRET = "test-only-jira-secret"
MAYA_JIRA = "test-jira-account-maya"
NOW = datetime.now(timezone.utc) - timedelta(minutes=5)
DAY = business_date(NOW)
WEEK = DAY - timedelta(days=(DAY.weekday() - 5) % 7)  # Saturday on/before DAY


@pytest.fixture()
def world(test_env, monkeypatch):
    client, SessionLocal = test_env
    monkeypatch.setattr(get_settings(), "github_webhook_secret", GH_SECRET)
    monkeypatch.setattr(get_settings(), "jira_webhook_secret", JIRA_SECRET)

    db = SessionLocal()
    users = {u.email.split("@")[0]: u for u in db.query(User).all()}
    maya, daniel = users["maya.fernando"], users["daniel.okafor"]
    alex, tech = users["alex.rivera"], users["tech.manager"]
    atlas = db.query(Project).filter_by(code="TECH-NOVA").one()
    orbit = Project(
        code="TECH-ORBIT",
        name="Orbit",
        department_code=DepartmentCode.TECHNOLOGY.value,
        department_name="Technology",
        status=ProjectStatus.ACTIVE.value,
        created_by_user_id=tech.id,
        project_manager_id=alex.id,
        justification="Test project",
    )
    db.add(orbit)
    db.flush()
    since = business_today() - timedelta(days=30)
    for project in (atlas, orbit):
        db.add(ProjectMembership(project_id=project.id, user_id=maya.id, start_date=since, created_by_user_id=tech.id))
    for project, kind, ref in [
        (atlas, "github_repo", "surge-global-pppm/nova"),
        (atlas, "github_repo", "surge-global-pppm/shared-ui"),
        (orbit, "github_repo", "surge-global-pppm/shared-ui"),
        (atlas, "jira_project", "NOVA"),
    ]:
        db.add(ProjectResource(project_id=project.id, kind=kind, ref=ref, created_by_user_id=alex.id))
    db.add(ExternalIdentity(user_id=maya.id, provider="github", handle="mfernando", email="maya.dev@example.test"))
    db.add(ExternalIdentity(user_id=maya.id, provider="jira", handle=MAYA_JIRA))
    db.add(ExternalIdentity(user_id=daniel.id, provider="github", handle="dokafor"))
    db.commit()
    ids = {"maya": maya.id, "daniel": daniel.id, "atlas": atlas.id, "orbit": orbit.id}
    db.close()
    yield client, SessionLocal, ids


# ---------- helpers ----------


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _gh(client, event: str, payload, delivery: str, *, secret: str = GH_SECRET, body: bytes | None = None, sig: str | None = None):
    raw = json.dumps(payload).encode()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "Content-Type": "application/json"}
    signature = sig if sig is not None else _sign(secret, raw)
    if signature:
        headers["X-Hub-Signature-256"] = signature
    return client.post("/api/integrations/github", content=body if body is not None else raw, headers=headers)


def _jira(client, payload, delivery: str, *, secret: str = JIRA_SECRET, sig: str | None = None):
    raw = json.dumps(payload).encode()
    headers = {"X-Atlassian-Webhook-Identifier": delivery, "Content-Type": "application/json"}
    signature = sig if sig is not None else _sign(secret, raw)
    if signature:
        headers["X-Hub-Signature"] = signature
    return client.post("/api/integrations/jira", content=raw, headers=headers)


def _commit(sha: str, *, username: str | None = "mfernando", email: str | None = None, message: str = "Fix login"):
    author = {"name": "Someone", "email": email}
    if username:
        author["username"] = username
    return {"id": sha, "timestamp": NOW.isoformat(), "message": message, "author": author}


def _push(repo: str, *commits):
    return {"repository": {"full_name": repo}, "sender": {"login": "mfernando"}, "commits": list(commits)}


def _jira_transition(*, account: str = MAYA_JIRA, change_id: int = 10124, field: str = "status", with_project: bool = True,
                     assignee: str | None = None):
    # issue.fields.assignee is a user object, or null when unassigned (Jira Cloud REST v3 issue fields).
    fields = {"summary": "Build login page", "assignee": {"accountId": assignee} if assignee else None}
    if with_project:
        fields["project"] = {"key": "NOVA"}
    return {
        "webhookEvent": "jira:issue_updated",
        "timestamp": int(NOW.timestamp() * 1000),
        "user": {"accountId": account},
        "issue": {"key": "NOVA-2", "fields": fields},
        "changelog": {"id": change_id, "items": [{"field": field, "fromString": "In Progress", "toString": "Done"}]},
    }


def _count(SessionLocal, model) -> int:
    db = SessionLocal()
    try:
        return db.query(model).count()
    finally:
        db.close()


def _rows(SessionLocal) -> dict[str, ActivityLog]:
    db = SessionLocal()
    try:
        return {r.external_event_id: r for r in db.query(ActivityLog).all()}
    finally:
        db.close()


def _nothing_stored(SessionLocal) -> bool:
    return all(_count(SessionLocal, m) == 0 for m in (ActivityLog, WebhookDelivery, DiscardedEventCount))


# ---------- signatures ----------


def test_documented_signature_vectors():
    secret = "It's a Secret to Everybody"
    # Jira: developer.atlassian.com "Testing the webhook payload validation" (plan Phase 0)
    jira_header = "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"
    assert jira_signature_ok(secret, b"Hello World!", jira_header)
    assert not jira_signature_ok(secret, b"Hello World?", jira_header)
    assert not jira_signature_ok(secret, b"Hello World!", jira_header.replace("sha256", "sha1"))
    assert not jira_signature_ok(secret, b"Hello World!", jira_header.split("=", 1)[1])  # no method
    assert not jira_signature_ok("", b"Hello World!", jira_header)
    # GitHub: docs.github.com "Validating webhook deliveries"
    gh_header = "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"
    assert github_signature_ok(secret, b"Hello, World!", gh_header)
    assert not github_signature_ok(secret, b"Hello, World?", gh_header)
    assert not github_signature_ok(secret, b"Hello, World!", "sha256=café")  # non-ASCII: False, no TypeError


def test_business_date_is_colombo_day():
    # Friday 20:00 UTC is Saturday 01:30 in Colombo: the next Saturday-Friday week.
    assert business_date(datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)) == date(2026, 12, 19)
    assert business_date(datetime(2026, 12, 18, 20, 0)) == date(2026, 12, 19)  # naive = UTC (SQLite)
    assert business_date(datetime(2026, 12, 18, 18, 29, tzinfo=timezone.utc)) == date(2026, 12, 18)


def test_jira_vector_passes_the_endpoint(world, monkeypatch):
    client, SessionLocal, _ = world
    monkeypatch.setattr(get_settings(), "jira_webhook_secret", "It's a Secret to Everybody")
    resp = client.post(
        "/api/integrations/jira",
        content=b"Hello World!",
        headers={
            "X-Hub-Signature": "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9",
            "X-Atlassian-Webhook-Identifier": "vector-1",
        },
    )
    assert resp.status_code == 400, resp.text  # signature accepted; the body simply is not JSON
    assert _nothing_stored(SessionLocal)


def test_bad_or_missing_signatures_store_nothing(world):
    client, SessionLocal, _ = world
    payload = _push("Surge-Global-PPPM/Nova", _commit("a1"))
    signed = json.dumps(payload).encode()

    tampered = signed.replace(b"Fix login", b"Fix logout")
    assert _gh(client, "push", payload, "d1", body=tampered, sig=_sign(GH_SECRET, signed)).status_code == 401
    assert _gh(client, "push", payload, "d2", sig="").status_code == 401
    assert _gh(client, "push", payload, "d3", secret="wrong-secret").status_code == 401
    assert _gh(client, "push", payload, "d4", sig=_sign(GH_SECRET, signed).replace("sha256=", "sha1=")).status_code == 401
    assert _gh(client, "ping", {"zen": "hi"}, "d5", sig="").status_code == 401  # even ping must be signed

    jira = _jira_transition()
    raw = json.dumps(jira).encode()
    assert _jira(client, jira, "j1", sig="").status_code == 401
    assert _jira(client, jira, "j2", secret="wrong-secret").status_code == 401
    sha1 = "sha1=" + hmac.new(JIRA_SECRET.encode(), raw, hashlib.sha1).hexdigest()
    assert _jira(client, jira, "j3", sig=sha1).status_code == 401  # valid sha1, but unknown method

    # Verify before parse: a non-JSON body with a wrong signature is 401, never 400.
    junk, bad_sig = b"not json", _sign("wrong-secret", b"not json")
    assert _gh(client, "push", None, "d6", body=junk, sig=bad_sig).status_code == 401
    resp = client.post(
        "/api/integrations/jira",
        content=junk,
        headers={"X-Hub-Signature": bad_sig, "X-Atlassian-Webhook-Identifier": "j4"},
    )
    assert resp.status_code == 401
    assert _nothing_stored(SessionLocal)


def test_empty_secret_refuses_everything(world, monkeypatch):
    client, SessionLocal, _ = world
    monkeypatch.setattr(get_settings(), "github_webhook_secret", "")
    monkeypatch.setattr(get_settings(), "jira_webhook_secret", "")
    # Signed with the empty key, which is what an attacker would try.
    assert _gh(client, "push", _push("Surge-Global-PPPM/Nova", _commit("a1")), "d1", secret="").status_code == 503
    assert _jira(client, _jira_transition(), "j1", secret="").status_code == 503
    assert _nothing_stored(SessionLocal)


# ---------- idempotency, ping, discard rules ----------


def test_ping_redelivery_unknown_account_and_privacy(world):
    client, SessionLocal, ids = world

    ping = _gh(client, "ping", {"zen": "Keep it simple", "hook_id": 1}, "ping-1")
    assert ping.status_code == 200 and ping.json() == {"status": "pong"}
    assert _nothing_stored(SessionLocal)

    # TC-16: same delivery twice, then the same commit in a different push
    push = _push("Surge-Global-PPPM/Nova", _commit("c1"))
    assert _gh(client, "push", push, "d1").json() == {"status": "ok"}
    assert _gh(client, "push", push, "d1").json() == {"status": "duplicate"}
    assert _gh(client, "push", push, "d2").status_code == 200
    assert _count(SessionLocal, ActivityLog) == 1
    assert _count(SessionLocal, WebhookDelivery) == 2

    # Unknown account: counter only
    stranger = _push("Surge-Global-PPPM/Nova", _commit("c2", username="some-bot", email="bot@example.test"))
    assert _gh(client, "push", stranger, "d3").status_code == 200
    assert _jira(client, _jira_transition(account="unknown-account"), "j1").status_code == 200
    db = SessionLocal()
    try:
        counts = {(r.day, r.source): r.count for r in db.query(DiscardedEventCount).all()}
    finally:
        db.close()
    assert counts == {(DAY, "github"): 1, (DAY, "jira"): 1}
    assert _count(SessionLocal, ActivityLog) == 1

    # TC-13: privacy switch off -> nothing stored, nothing counted
    maya_hdrs = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    resp = client.put("/api/auth/me/privacy", headers=maya_hdrs, json={"github_enabled": False, "jira_enabled": False})
    assert resp.status_code == 200, resp.text
    assert _gh(client, "push", _push("Surge-Global-PPPM/Nova", _commit("c3")), "d4").status_code == 200
    assert _jira(client, _jira_transition(change_id=2), "j2").status_code == 200
    assert _count(SessionLocal, ActivityLog) == 1
    db = SessionLocal()
    try:
        assert sum(r.count for r in db.query(DiscardedEventCount).all()) == 2
    finally:
        db.close()


def test_nothing_is_stored_about_people_who_left(world):
    client, SessionLocal, ids = world
    db = SessionLocal()
    db.get(User, ids["maya"]).is_active = False
    db.commit()
    db.close()
    resp = _gh(client, "push", _push("surge-global-pppm/nova", _commit("a" * 40)), "left-1")
    assert resp.status_code == 200 and _rows(SessionLocal) == {}


def test_concurrent_duplicate_commit_keeps_rest_of_delivery(world, monkeypatch):
    client, SessionLocal, _ = world
    assert _gh(client, "push", _push("Surge-Global-PPPM/Nova", _commit("c1")), "d1").status_code == 200
    # Simulate a concurrent delivery storing c1 between the existence check and the insert.
    real, seen = integrations_repo.activity_exists, []

    def racy(db, *, external_event_id):  # the pre-check misses it; the re-check after the error finds it
        seen.append(external_event_id)
        return seen.count(external_event_id) > 1 and real(db, external_event_id=external_event_id)

    monkeypatch.setattr(integrations_repo, "activity_exists", racy)
    resp = _gh(client, "push", _push("Surge-Global-PPPM/Nova", _commit("c1"), _commit("c2")), "d2")
    assert resp.json() == {"status": "ok"}, resp.text
    assert set(_rows(SessionLocal)) == {"surge-global-pppm/nova:c1", "surge-global-pppm/nova:c2"}
    assert _count(SessionLocal, WebhookDelivery) == 2


# ---------- matching (TC-17) and event types ----------


def test_tc17_matching_and_per_commit_authors(world):
    client, SessionLocal, ids = world

    mixed = _push(
        "Surge-Global-PPPM/Nova",
        _commit("n1"),  # Maya by GitHub username
        _commit("n2", username=None, email="Maya.Dev@example.test"),  # Maya by commit email
        _commit("n3", username="dokafor"),  # Daniel: not a member of ATLAS
        _commit("n4", username="ghost", email="ghost@example.test"),  # unknown: discarded
    )
    assert _gh(client, "push", mixed, "d1").status_code == 200
    assert _gh(client, "push", _push("Surge-Global-PPPM/sandbox-experiments", _commit("s1")), "d2").status_code == 200
    assert _gh(client, "push", _push("Surge-Global-PPPM/shared-ui", _commit("u1")), "d3").status_code == 200

    rows = _rows(SessionLocal)
    assert set(rows) == {
        "surge-global-pppm/nova:n1",
        "surge-global-pppm/nova:n2",
        "surge-global-pppm/nova:n3",
        "surge-global-pppm/sandbox-experiments:s1",
        "surge-global-pppm/shared-ui:u1",
    }
    n1, n2, n3 = (rows[f"surge-global-pppm/nova:{k}"] for k in ("n1", "n2", "n3"))
    assert (n1.user_id, n1.project_id, n1.match_status) == (ids["maya"], ids["atlas"], "matched")
    assert (n2.user_id, n2.match_status) == (ids["maya"], "matched")
    assert (n3.user_id, n3.project_id, n3.match_status) == (ids["daniel"], None, "needs_project")
    assert rows["surge-global-pppm/sandbox-experiments:s1"].match_status == "needs_project"
    assert rows["surge-global-pppm/shared-ui:u1"].match_status == "ambiguous"

    pr = {"number": 7, "title": "Login page", "created_at": NOW.isoformat(), "merged": False, "merged_at": None}
    repo = {"full_name": "Surge-Global-PPPM/Nova"}
    sender = {"login": "MFernando"}  # GitHub logins are case-insensitive
    _gh(client, "pull_request", {"action": "opened", "pull_request": pr, "repository": repo, "sender": sender}, "p1")
    _gh(client, "pull_request", {"action": "closed", "pull_request": pr, "repository": repo, "sender": sender}, "p2")
    merged = {**pr, "merged": True, "merged_at": NOW.isoformat()}
    _gh(client, "pull_request", {"action": "closed", "pull_request": merged, "repository": repo, "sender": sender}, "p3")
    review = {"id": 91, "user": {"login": "mfernando"}, "state": "approved", "submitted_at": None}
    _gh(client, "pull_request_review", {"action": "submitted", "review": review, "pull_request": pr, "repository": repo}, "r1")
    review = {**review, "id": 92, "submitted_at": NOW.isoformat()}
    _gh(client, "pull_request_review", {"action": "submitted", "review": review, "pull_request": pr, "repository": repo}, "r2")

    rows = _rows(SessionLocal)
    assert rows["surge-global-pppm/nova:pr:7:opened"].event_type == "pull_request"
    assert rows["surge-global-pppm/nova:pr:7:merged"].match_status == "matched"
    assert "surge-global-pppm/nova:review:91" not in rows  # submitted_at null
    assert rows["surge-global-pppm/nova:review:92"].event_type == "review"
    assert len(rows) == 8  # closed-unmerged PR stored nothing


def test_tc15_jira_status_transition(world):
    client, SessionLocal, ids = world
    assert _jira(client, _jira_transition(), "j1").json() == {"status": "ok"}
    assert _jira(client, _jira_transition(), "j1").json() == {"status": "duplicate"}
    # No status item, or another event type: nothing stored
    assert _jira(client, _jira_transition(change_id=2, field="summary"), "j2").status_code == 200
    created = {**_jira_transition(change_id=3), "webhookEvent": "jira:issue_created"}
    assert _jira(client, created, "j3").status_code == 200
    # Project key falls back to the issue key prefix when fields.project is absent
    assert _jira(client, _jira_transition(change_id=4, with_project=False), "j4").status_code == 200

    rows = _rows(SessionLocal)
    assert set(rows) == {"jira:NOVA-2:10124", "jira:NOVA-2:4"}
    row = rows["jira:NOVA-2:10124"]
    assert (row.status_from, row.status_to, row.event_type) == ("In Progress", "Done", "issue_transition")
    assert (row.user_id, row.project_id, row.match_status, row.resource_ref) == (ids["maya"], ids["atlas"], "matched", "NOVA")
    assert abs(row.occurred_at.replace(tzinfo=timezone.utc) - NOW) < timedelta(seconds=1)  # epoch ms
    assert rows["jira:NOVA-2:4"].match_status == "matched"


DANIEL_JIRA = "test-jira-account-daniel"


def _link_daniel_jira(SessionLocal, ids) -> None:
    db = SessionLocal()
    db.add(ExternalIdentity(user_id=ids["daniel"], provider="jira", handle=DANIEL_JIRA))
    db.commit()
    db.close()


def _discarded(SessionLocal) -> int:
    db = SessionLocal()
    try:
        return sum(r.count for r in db.query(DiscardedEventCount).all())
    finally:
        db.close()


def test_hand_back_stores_one_row_per_person(world):
    client, SessionLocal, ids = world
    _link_daniel_jira(SessionLocal, ids)
    # Daniel moves Maya's issue: his row is activity, hers carries the time. Each is matched through that
    # person's own memberships (Daniel has none on Nova here, so his row needs a project).
    assert _jira(client, _jira_transition(account=DANIEL_JIRA, assignee=MAYA_JIRA), "j1").json() == {"status": "ok"}
    rows = _rows(SessionLocal)
    assert set(rows) == {"jira:NOVA-2:10124", "jira:NOVA-2:10124:assignee"}
    actor, owner = rows["jira:NOVA-2:10124"], rows["jira:NOVA-2:10124:assignee"]
    assert (actor.user_id, actor.role, actor.external_actor, actor.match_status) == (ids["daniel"], "actor", DANIEL_JIRA, "needs_project")
    assert (owner.user_id, owner.role, owner.external_actor, owner.match_status) == (ids["maya"], "assignee", MAYA_JIRA, "matched")
    assert owner.project_id == ids["atlas"]
    # The same transition in another delivery stores nothing new.
    assert _jira(client, _jira_transition(account=DANIEL_JIRA, assignee=MAYA_JIRA), "j2").status_code == 200
    assert len(_rows(SessionLocal)) == 2

    # Unassigned (null) or self-assigned: one row, role both, as before.
    assert _jira(client, _jira_transition(change_id=2), "j3").status_code == 200
    assert _jira(client, _jira_transition(change_id=3, assignee=MAYA_JIRA), "j4").status_code == 200
    # Assignee not linked to anyone: the actor keeps the time; the unknown assignee is not counted.
    assert _jira(client, _jira_transition(change_id=4, assignee="unknown-account"), "j5").status_code == 200
    rows = _rows(SessionLocal)
    for cid in (2, 3, 4):
        assert (rows[f"jira:NOVA-2:{cid}"].user_id, rows[f"jira:NOVA-2:{cid}"].role) == (ids["maya"], "both")
    assert len(rows) == 5 and _discarded(SessionLocal) == 0


def test_hand_back_privacy_and_unknown_actor_per_person(world):
    client, SessionLocal, ids = world
    _link_daniel_jira(SessionLocal, ids)
    # Unknown actor, linked assignee: Maya's row is stored, the actor only counts as discarded.
    assert _jira(client, _jira_transition(account="unknown-account", assignee=MAYA_JIRA), "j1").status_code == 200
    rows = _rows(SessionLocal)
    assert set(rows) == {"jira:NOVA-2:10124:assignee"} and rows["jira:NOVA-2:10124:assignee"].role == "assignee"
    assert _discarded(SessionLocal) == 1
    # Redelivered under a new id: nothing stored, nothing counted twice.
    assert _jira(client, _jira_transition(account="unknown-account", assignee=MAYA_JIRA), "j2").status_code == 200
    assert len(_rows(SessionLocal)) == 1 and _discarded(SessionLocal) == 1

    # Maya switches Jira off: Daniel's move stores only his actor row; she is not counted as discarded.
    maya_hdrs = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    assert client.put("/api/auth/me/privacy", headers=maya_hdrs, json={"jira_enabled": False}).status_code == 200
    assert _jira(client, _jira_transition(account=DANIEL_JIRA, assignee=MAYA_JIRA, change_id=2), "j3").status_code == 200
    rows = _rows(SessionLocal)
    assert "jira:NOVA-2:2:assignee" not in rows
    assert (rows["jira:NOVA-2:2"].user_id, rows["jira:NOVA-2:2"].role) == (ids["daniel"], "actor")
    assert _discarded(SessionLocal) == 1

    # Maya back on, Daniel off: only Maya's assignee row.
    assert client.put("/api/auth/me/privacy", headers=maya_hdrs, json={"jira_enabled": True}).status_code == 200
    daniel_hdrs = _auth(_login(client, "daniel.okafor@surge.global")["access_token"])
    assert client.put("/api/auth/me/privacy", headers=daniel_hdrs, json={"jira_enabled": False}).status_code == 200
    assert _jira(client, _jira_transition(account=DANIEL_JIRA, assignee=MAYA_JIRA, change_id=3), "j4").status_code == 200
    rows = _rows(SessionLocal)
    assert "jira:NOVA-2:3" not in rows and rows["jira:NOVA-2:3:assignee"].user_id == ids["maya"]

    # Maya's own evidence list shows the role; it never names Daniel's account.
    week = client.get(f"/api/integrations/evidence?week_start={WEEK.isoformat()}", headers=maya_hdrs)
    assert week.status_code == 200, week.text
    assert {e["role"] for e in week.json()} == {"assignee"}
    assert DANIEL_JIRA not in week.text


LIAM_JIRA = "test-jira-account-liam"


def test_reassignment_while_in_progress_closes_and_opens_assignee_windows(world):
    client, SessionLocal, ids = world
    db = SessionLocal()
    liam = db.query(User).filter_by(email="liam.perera@surge.global").one().id
    tech = db.query(User).filter_by(email="tech.manager@surge.global").one().id
    db.add(ExternalIdentity(user_id=liam, provider="jira", handle=LIAM_JIRA))
    db.add(ProjectMembership(project_id=ids["atlas"], user_id=liam, start_date=business_today() - timedelta(days=30),
                             created_by_user_id=tech))
    db.commit()
    db.close()
    mon = WEEK - timedelta(days=5)

    def send(change_id, day, hhmm, account, item, status, assignee):
        h, m = map(int, hhmm.split(":"))
        p = _jira_transition(account=account, change_id=change_id, assignee=assignee)
        p["timestamp"] = int(datetime.combine(day, time(h, m), tzinfo=BUSINESS_TZ).timestamp() * 1000)
        p["changelog"]["items"] = [item]
        p["issue"]["fields"]["status"] = {"name": status}
        assert _jira(client, p, f"j{change_id}").status_code == 200

    def handover(old, new):  # changelog item shape for a user field: account ids in from / to
        return {"field": "assignee", "fieldtype": "jira", "fieldId": "assignee",
                "from": old, "fromString": "Old Person", "to": new, "toString": "New Person"}

    status = lambda f, t: {"field": "status", "fromString": f, "toString": t}
    send(1, mon, "10:00", MAYA_JIRA, status("To Do", "In Progress"), "In Progress", MAYA_JIRA)
    send(2, mon, "11:00", MAYA_JIRA, handover(MAYA_JIRA, LIAM_JIRA), "In Progress", LIAM_JIRA)
    send(3, mon + timedelta(days=2), "12:00", LIAM_JIRA, status("In Progress", "Review"), "Review", LIAM_JIRA)
    # Reassigned while not In Progress: no window changes hands, nothing stored.
    send(4, mon + timedelta(days=2), "13:00", LIAM_JIRA, handover(LIAM_JIRA, MAYA_JIRA), "Review", MAYA_JIRA)

    rows = {k: (r.user_id, r.role, r.external_actor, r.status_from, r.status_to, r.match_status)
            for k, r in _rows(SessionLocal).items()}
    assert rows == {
        "jira:NOVA-2:1": (ids["maya"], "both", MAYA_JIRA, "To Do", "In Progress", "matched"),
        "jira:NOVA-2:2:from": (ids["maya"], "assignee", MAYA_JIRA, "In Progress", None, "matched"),
        "jira:NOVA-2:2:to": (liam, "assignee", LIAM_JIRA, None, "In Progress", "matched"),
        "jira:NOVA-2:3": (liam, "both", LIAM_JIRA, "In Progress", "Review", "matched"),
    }
    # Handed to an account nobody is linked to: only the old assignee's closer, and nothing is counted.
    send(5, mon + timedelta(days=3), "10:00", LIAM_JIRA, handover(LIAM_JIRA, "unknown-account"), "In Progress", None)
    assert set(_rows(SessionLocal)) - set(rows) == {"jira:NOVA-2:5:from"}
    assert _discarded(SessionLocal) == 0


# ---------- employee and manager views ----------


def test_evidence_own_rows_assign_and_manager_presence(world):
    client, SessionLocal, ids = world
    secret_message = "Rotate staging password"
    _gh(client, "push", _push("Surge-Global-PPPM/Nova", _commit("n1", message=secret_message), _commit("n3", username="dokafor")), "d1")
    _gh(client, "push", _push("Surge-Global-PPPM/sandbox-experiments", _commit("s1")), "d2")
    _gh(client, "push", _push("Surge-Global-PPPM/shared-ui", _commit("u1")), "d3")

    maya_hdrs = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    daniel_hdrs = _auth(_login(client, "daniel.okafor@surge.global")["access_token"])
    url = f"/api/integrations/evidence?week_start={WEEK.isoformat()}"

    mine = client.get(url, headers=maya_hdrs)
    assert mine.status_code == 200, mine.text
    by_ref = {e["resource_ref"]: e for e in mine.json()}
    assert len(mine.json()) == 3 and secret_message in {e["detail"] for e in mine.json()}
    assert [e["resource_ref"] for e in client.get(url, headers=daniel_hdrs).json()] == ["surge-global-pppm/nova"]
    friday = (WEEK + timedelta(days=6)).isoformat()
    assert client.get(f"/api/integrations/evidence?week_start={friday}", headers=maya_hdrs).status_code == 422

    sandbox = by_ref["surge-global-pppm/sandbox-experiments"]["id"]
    shared = by_ref["surge-global-pppm/shared-ui"]["id"]
    assign = lambda eid, body, hdrs=maya_hdrs: client.post(f"/api/integrations/evidence/{eid}/assign", headers=hdrs, json=body)

    db = SessionLocal()
    aurora = db.query(Project).filter_by(code="DES-AURORA").one().id
    db.close()
    assert assign(sandbox, {"project_id": aurora}).status_code == 403  # not a member
    assert assign(sandbox, {"project_id": ids["atlas"]}, daniel_hdrs).status_code == 404  # not his
    assert assign(sandbox, {"project_id": ids["atlas"], "dismiss": True}).status_code == 422
    assert assign(sandbox, {}).status_code == 422
    done = assign(sandbox, {"project_id": ids["orbit"]})
    assert done.status_code == 200 and (done.json()["match_status"], done.json()["project_id"]) == ("matched", ids["orbit"])
    assert assign(shared, {"dismiss": True}).json()["match_status"] == "dismissed"

    # Daniel moves Maya's issue on another day: her matched assignee row alone does not light that day.
    _link_daniel_jira(SessionLocal, ids)
    quiet = WEEK if DAY != WEEK else WEEK + timedelta(days=1)
    moved = {**_jira_transition(account=DANIEL_JIRA, assignee=MAYA_JIRA),
             "timestamp": int(datetime.combine(quiet, time(12), tzinfo=BUSINESS_TZ).timestamp() * 1000)}
    assert _jira(client, moved, "j1").status_code == 200
    assert _rows(SessionLocal)["jira:NOVA-2:10124:assignee"].match_status == "matched"

    # Manager-safe presence: booleans only
    presence_url =f"/api/integrations/evidence-presence?user_id={ids['maya']}&week_start={WEEK.isoformat()}"
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    resp = client.get(presence_url, headers=alex_hdrs)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "detail" not in resp.text and secret_message not in resp.text and "nova" not in resp.text
    days = {p["project_code"]: {d["day"]: d["has_evidence"] for d in p["days"]} for p in body["projects"]}
    assert set(days) == {"TECH-NOVA", "TECH-ORBIT"}
    assert days["TECH-NOVA"][DAY.isoformat()] is True and days["TECH-ORBIT"][DAY.isoformat()] is True
    assert sum(days["TECH-NOVA"].values()) == 1  # one flag for the day, never a count
    assert days["TECH-NOVA"][quiet.isoformat()] is False
    for schema in (EvidencePresenceOut, ProjectPresenceOut, DayPresenceOut):
        assert "detail" not in schema.model_fields

    nina_hdrs = _auth(_login(client, "nina.kaur@surge.global")["access_token"])
    forbidden = client.get(presence_url, headers=nina_hdrs)
    assert forbidden.status_code == 403
    assert client.get(presence_url, headers=daniel_hdrs).status_code == 403
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    assert client.get(presence_url, headers=tech_hdrs).status_code == 200

    # Unknown user id: indistinguishable from forbidden, except for Leadership
    unknown_url = f"/api/integrations/evidence-presence?user_id=no-such-user&week_start={WEEK.isoformat()}"
    unknown = client.get(unknown_url, headers=alex_hdrs)
    assert (unknown.status_code, unknown.json()) == (403, forbidden.json())
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    assert client.get(unknown_url, headers=lead_hdrs).status_code == 404

    # Every 403 above left an rbac.denied audit row
    logs = client.get("/api/security/audit-logs?event_type=rbac.denied", headers=lead_hdrs).json()
    denied_targets = {(l["actor_email"], l["target_user_id"]) for l in logs}
    assert ("nina.kaur@surge.global", ids["maya"]) in denied_targets
    assert ("daniel.okafor@surge.global", ids["maya"]) in denied_targets
    assert ("alex.rivera@surge.global", "no-such-user") in denied_targets
    assert any(l["metadata_json"].get("activity_id") == sandbox for l in logs)


def test_colombo_midnight_commit_lands_in_the_new_week(world):
    client, _, ids = world
    # Saturday 00:30 Colombo is Friday 19:00 UTC: it belongs to WEEK, not the week before.
    edge = datetime.combine(WEEK, time(0, 30), tzinfo=BUSINESS_TZ)
    commit = {**_commit("edge"), "timestamp": edge.isoformat()}
    assert _gh(client, "push", _push("Surge-Global-PPPM/Nova", commit), "d1").status_code == 200

    maya_hdrs = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    evidence = lambda week: client.get(f"/api/integrations/evidence?week_start={week.isoformat()}", headers=maya_hdrs).json()
    assert [e["resource_ref"] for e in evidence(WEEK)] == ["surge-global-pppm/nova"]
    assert evidence(WEEK - timedelta(days=7)) == []

    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    resp = client.get(
        f"/api/integrations/evidence-presence?user_id={ids['maya']}&week_start={WEEK.isoformat()}", headers=lead_hdrs
    )
    assert resp.status_code == 200, resp.text
    atlas = next(p for p in resp.json()["projects"] if p["project_code"] == "TECH-NOVA")
    assert {d["day"]: d["has_evidence"] for d in atlas["days"]}[WEEK.isoformat()] is True


# ---------- Characters PostgreSQL refuses (US19) ----------


@pytest.mark.parametrize("bad", ["\x00", "\ud800"])  # sent as the JSON escapes \\u0000 and \\ud800
def test_github_push_with_unstorable_characters_is_stored_without_them(world, bad):
    client, SessionLocal, ids = world
    push = _push(f"surge-global-pppm/no{bad}va",
                 _commit(f"{bad}abc", username=f"mfer{bad}nando", message=f"Fix{bad} login"), _commit("def"))
    assert _gh(client, "push", push, "bad-1", secret="wrong").status_code == 401
    assert _gh(client, "push", push, "bad-1").json() == {"status": "ok"}
    assert _gh(client, "push", push, "bad-1").json() == {"status": "duplicate"}
    with SessionLocal() as db:
        stored = {(r.external_event_id, r.external_actor, r.resource_ref, r.detail, r.project_id) for r in db.query(ActivityLog)}
    repo = "surge-global-pppm/nova"
    assert stored == {(f"{repo}:abc", "mfernando", repo, "Fix login", ids["atlas"]),
                      (f"{repo}:def", "mfernando", repo, "Fix login", ids["atlas"])}


@pytest.mark.parametrize("bad", ["\x00", "\ud800"])
def test_jira_change_with_unstorable_characters_is_stored_without_them(world, bad):
    client, SessionLocal, ids = world
    change = _jira_transition(account=f"{MAYA_JIRA}{bad}")
    change["issue"]["key"] = f"NOVA{bad}-2"
    change["issue"]["fields"]["project"]["key"] = f"NO{bad}VA"
    change["issue"]["fields"]["summary"] = f"Build{bad} login page"
    change["changelog"]["id"] = f"10{bad}124"
    change["changelog"]["items"][0]["toString"] = f"Do{bad}ne"
    assert _jira(client, change, "bad-1", secret="wrong").status_code == 401
    assert _jira(client, change, "bad-1").json() == {"status": "ok"}
    with SessionLocal() as db:
        r = db.query(ActivityLog).one()
    assert (r.external_event_id, r.external_actor, r.resource_ref, r.detail, r.status_to, r.project_id) == (
        "jira:NOVA-2:10124", MAYA_JIRA, "NOVA", "NOVA-2 Build login page", "Done", ids["atlas"])
