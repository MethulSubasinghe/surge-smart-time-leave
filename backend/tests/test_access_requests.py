from conftest import _auth, _login

from app.core.events import event_bus
from app.modules.projects.contracts import projects_contract

IT_EMAIL = "it.manager@surge.global"


def _atlas_with_resources(client, alex_hdrs, tech_hdrs, member_ids: list[str]) -> tuple[dict, dict]:
    """Seeded active TECH-NOVA (PM Alex): add members, register the four TC-10 resources."""
    atlas = next(
        p for p in client.get("/api/projects", headers=alex_hdrs).json() if p["code"] == "TECH-NOVA"
    )
    for uid in member_ids:
        resp = client.post(f"/api/projects/{atlas['id']}/members", headers=tech_hdrs, json={"user_id": uid})
        assert resp.status_code == 201, resp.text
    resources = {}
    for kind, ref in [
        ("jira_project", "NOVA"),
        ("github_repo", "Surge-Global-PPPM/Nova"),
        ("github_repo", "Surge-Global-PPPM/shared-ui"),
        ("test_environment", "nova-staging"),
    ]:
        resp = client.post(
            f"/api/projects/{atlas['id']}/resources", headers=alex_hdrs, json={"kind": kind, "ref": ref}
        )
        assert resp.status_code == 201, resp.text
        resources[resp.json()["ref"]] = resp.json()["id"]
    return atlas, resources


def test_tc11_tc12_request_review_identities_and_events(test_env):
    client, SessionLocal = test_env
    alex = _login(client, "alex.rivera@surge.global")
    alex_hdrs = _auth(alex["access_token"])
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    it = _login(client, IT_EMAIL)
    it_hdrs = _auth(it["access_token"])
    lead_hdrs = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    daniel = _login(client, "daniel.okafor@surge.global")
    daniel_id = daniel["user"]["id"]

    assert it["user"]["capabilities"]["can_review_access_requests"] is True
    assert alex["user"]["capabilities"]["can_review_access_requests"] is False

    atlas, res = _atlas_with_resources(client, alex_hdrs, tech_hdrs, [daniel_id])
    url = f"/api/projects/{atlas['id']}/access-requests"

    # TC-11: four pending requests for Daniel; Daniel has no contract end, so no expiry
    ids = {}
    for ref, rid in res.items():
        resp = client.post(url, headers=alex_hdrs, json={"resource_id": rid, "target_user_id": daniel_id, "reason": "Onboarding"})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert (body["status"], body["type"], body["expires_at"]) == ("pending", "grant", None)
        ids[ref] = body["id"]

    dup = client.post(url, headers=alex_hdrs, json={"resource_id": res["NOVA"], "target_user_id": daniel_id})
    assert dup.status_code == 409

    queue = client.get("/api/access-requests?status=pending", headers=it_hdrs)
    assert queue.status_code == 200, queue.text
    assert {r["id"] for r in queue.json()} == set(ids.values())
    assert client.get("/api/access-requests", headers=alex_hdrs).status_code == 403

    # Non-IT review is refused and audited
    denied = client.post(f"/api/access-requests/{ids['NOVA']}/review", headers=alex_hdrs, json={"decision": "approve", "handle": "x"})
    assert denied.status_code == 403
    logs = client.get("/api/security/audit-logs?event_type=rbac.denied", headers=lead_hdrs).json()
    assert any(l["metadata_json"].get("access_request_id") == ids["NOVA"] for l in logs)

    captured = []
    event_bus.subscribe("projects.access_granted", captured.append)
    event_bus.subscribe("projects.access_rejected", captured.append)
    try:
        review = lambda ref, body: client.post(f"/api/access-requests/{ids[ref]}/review", headers=it_hdrs, json=body)

        # TC-12: IT may still type the tool account on a first Jira / GitHub approval (fallback to self-connect)
        nova = review("NOVA", {"decision": "approve", "handle": " 5b10ac8d82e05b22cc7d4ef5 "})
        assert (nova.status_code, nova.json()["account_linked"]) == (200, True)
        gh = review("surge-global-pppm/nova", {"decision": "approve", "handle": "DOkafor", "email": "Daniel.Okafor@example.com"})
        assert gh.status_code == 200, gh.text
        # Second GitHub approval for Daniel needs no handle
        assert review("surge-global-pppm/shared-ui", {"decision": "approve"}).json()["account_linked"] is True

        # Reject needs a note
        assert review("nova-staging", {"decision": "reject"}).status_code == 400
        assert review("nova-staging", {"decision": "reject", "review_note": "   "}).status_code == 400
        assert review("nova-staging", {"decision": "reject", "review_note": "VPN account pending"}).status_code == 200
        assert review("nova-staging", {"decision": "approve"}).status_code == 409
    finally:
        event_bus.unsubscribe("projects.access_granted", captured.append)
        event_bus.unsubscribe("projects.access_rejected", captured.append)

    assert [e.name for e in captured] == ["projects.access_granted"] * 3 + ["projects.access_rejected"]
    # IT typed the accounts, so Daniel is never asked to connect them himself
    events = {n["event"] for n in client.get("/api/notifications", headers=_auth(daniel["access_token"])).json()}
    assert "projects.account_connect_needed" not in events
    assert captured[-1].payload == {
        "access_request_id": ids["nova-staging"],
        "project_id": atlas["id"],
        "resource_kind": "test_environment",
        "resource_ref": "nova-staging",
        "review_note": "VPN account pending",
        "target_user_id": daniel_id,
        "requested_by_user_id": alex["user"]["id"],
    }

    # Alex sees three approved and one rejected with the reason
    seen = {r["resource_ref"]: r for r in client.get(url, headers=alex_hdrs).json()}
    assert [seen[ref]["status"] for ref in ids] == ["approved", "approved", "approved", "rejected"]
    assert seen["nova-staging"]["review_note"] == "VPN account pending"
    assert client.get(url, headers=tech_hdrs).status_code == 200
    assert client.get(url, headers=lead_hdrs).status_code == 200
    assert client.get(url, headers=_auth(daniel["access_token"])).status_code == 403

    linked = client.get("/api/security/audit-logs?event_type=external_identity.linked", headers=lead_hdrs).json()
    assert len(linked) == 2

    db = SessionLocal()
    try:
        find = projects_contract.find_user_by_external_handle
        assert find(db, provider="github", handle="DOKAFOR") == daniel_id
        assert find(db, provider="github", handle="nobody", email="daniel.okafor@EXAMPLE.com") == daniel_id
        assert find(db, provider="jira", handle="5b10ac8d82e05b22cc7d4ef5") == daniel_id
        assert find(db, provider="github", handle="nobody") is None
        assert find(db, provider="jira", email="daniel.okafor@example.com") is None
    finally:
        db.close()


def test_member_rules_expiry_and_duplicate_handle(test_env):
    client, _ = test_env
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    it_hdrs = _auth(_login(client, IT_EMAIL)["access_token"])
    nina_hdrs = _auth(_login(client, "nina.kaur@surge.global")["access_token"])
    daniel_id = _login(client, "daniel.okafor@surge.global")["user"]["id"]
    maya_id = _login(client, "maya.fernando@surge.global")["user"]["id"]

    atlas, res = _atlas_with_resources(client, alex_hdrs, tech_hdrs, [daniel_id])
    url = f"/api/projects/{atlas['id']}/access-requests"
    repo = res["surge-global-pppm/nova"]

    # Maya is not yet a member; Nina is not this project's PM
    assert client.post(url, headers=alex_hdrs, json={"resource_id": repo, "target_user_id": maya_id}).status_code == 400
    assert client.post(url, headers=nina_hdrs, json={"resource_id": repo, "target_user_id": daniel_id}).status_code == 403

    daniel_req = client.post(url, headers=alex_hdrs, json={"resource_id": repo, "target_user_id": daniel_id}).json()
    assert client.post(
        f"/api/access-requests/{daniel_req['id']}/review", headers=it_hdrs, json={"decision": "approve", "handle": "dokafor"}
    ).status_code == 200

    # Maya joins; expiry defaults to her contract end
    assert client.post(f"/api/projects/{atlas['id']}/members", headers=tech_hdrs, json={"user_id": maya_id}).status_code == 201
    maya_req = client.post(url, headers=alex_hdrs, json={"resource_id": repo, "target_user_id": maya_id})
    assert maya_req.status_code == 201, maya_req.text
    assert maya_req.json()["expires_at"] == "2027-03-01"

    # Daniel's GitHub handle (any case) cannot be linked to Maya
    review_url = f"/api/access-requests/{maya_req.json()['id']}/review"
    clash = client.post(review_url, headers=it_hdrs, json={"decision": "approve", "handle": "DOkafor"})
    assert clash.status_code == 409, clash.text
    ok = client.post(review_url, headers=it_hdrs, json={"decision": "approve", "handle": "mfernando"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"


def test_review_fixes_stale_email_handle_and_type(test_env):
    from datetime import timedelta

    from app.modules.projects.models import ProjectMembership

    client, SessionLocal = test_env
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    it_hdrs = _auth(_login(client, IT_EMAIL)["access_token"])
    daniel_id = _login(client, "daniel.okafor@surge.global")["user"]["id"]
    maya_id = _login(client, "maya.fernando@surge.global")["user"]["id"]

    atlas, res = _atlas_with_resources(client, alex_hdrs, tech_hdrs, [daniel_id, maya_id])
    url = f"/api/projects/{atlas['id']}/access-requests"
    create = lambda rid, uid, **extra: client.post(url, headers=alex_hdrs, json={"resource_id": rid, "target_user_id": uid, **extra})
    review = lambda rid, body: client.post(f"/api/access-requests/{rid}/review", headers=it_hdrs, json=body)

    # A client-sent type is ignored: every PM request is a grant
    nova = create(res["surge-global-pppm/nova"], daniel_id, type="revoke")
    assert nova.status_code == 201, nova.text
    assert nova.json()["type"] == "grant"

    # "@DOkafor" is stored as "dokafor"
    assert review(nova.json()["id"], {"decision": "approve", "handle": "@DOkafor"}).status_code == 200

    # Later approval: a different handle is refused; the same handle stores the missing email
    ui = create(res["surge-global-pppm/shared-ui"], daniel_id).json()["id"]
    clash = review(ui, {"decision": "approve", "handle": "someone-else"})
    assert clash.status_code == 409 and "different github account" in clash.json()["detail"]
    ok = review(ui, {"decision": "approve", "handle": "DOKAFOR", "email": "D.Okafor@example.com"})
    assert ok.status_code == 200, ok.text

    # Daniel's email cannot be linked to Maya
    maya_req = create(res["surge-global-pppm/nova"], maya_id).json()["id"]
    taken = review(maya_req, {"decision": "approve", "handle": "mfernando", "email": "d.okafor@EXAMPLE.com"})
    assert taken.status_code == 409 and "already linked to another person" in taken.json()["detail"]

    # Maya leaves the project (membership ended yesterday) while her request is pending
    members = client.get(f"/api/projects/{atlas['id']}/members", headers=tech_hdrs).json()
    maya_membership = next(m["id"] for m in members if m["user_id"] == maya_id)
    assert client.delete(f"/api/projects/{atlas['id']}/members/{maya_membership}", headers=tech_hdrs).status_code == 200
    db = SessionLocal()
    try:
        row = db.get(ProjectMembership, maya_membership)
        row.end_date -= timedelta(days=1)  # removal is inclusive of today, so step back a day
        db.commit()

        stale = review(maya_req, {"decision": "approve", "handle": "mfernando"})
        assert stale.status_code == 409 and stale.json()["detail"].startswith("Request is stale")

        find = projects_contract.find_user_by_external_handle
        assert find(db, provider="github", handle="DOkafor") == daniel_id
        assert find(db, provider="github", email="d.okafor@example.com") == daniel_id
        assert find(db, provider="github", handle="mfernando") is None
    finally:
        db.close()
