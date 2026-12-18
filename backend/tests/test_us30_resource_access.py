import httpx
import pytest
from conftest import _auth, _login


@pytest.fixture()
def env(test_env, monkeypatch):
    """Seeded TECH-ATLAS (PM Alex; Daniel and Maya members) with Jira and GitHub connected by IT."""

    def offline(*args, **kwargs):
        raise httpx.ConnectError("worktool APIs are offline in tests")

    # IT grants call Jira/GitHub live; force the recorded-locally path instead of the network.
    monkeypatch.setattr("app.modules.integrations.service.httpx.Client", offline)
    client, _ = test_env
    logins = {
        name: _login(client, f"{email}@surge.global")
        for name, email in {
            "alex": "alex.rivera",
            "kevin": "kevin.rodrigo",
            "amara": "amara.sen",
            "elena": "elena.vance",
            "daniel": "daniel.okafor",
            "maya": "maya.fernando",
            "liam": "liam.perera",
        }.items()
    }
    hdrs = {name: _auth(u["access_token"]) for name, u in logins.items()}
    ids = {name: u["user"]["id"] for name, u in logins.items()}
    client.put(
        "/api/integrations/org/jira",
        headers=hdrs["kevin"],
        json={"base_url": "https://surgeglobal.atlassian.net", "account_email": "it@surge.global", "api_token": "jira-tok-1234"},
    ).raise_for_status()
    client.put(
        "/api/integrations/org/github",
        headers=hdrs["kevin"],
        json={"organization_name": "Surge-Global-PPPM", "api_token": "ghp-tok-5678"},
    ).raise_for_status()
    atlas = next(p for p in client.get("/api/projects", headers=hdrs["elena"]).json() if p["code"] == "TECH-ATLAS")
    return client, hdrs, ids, atlas


def _request(client, hdrs, atlas, target_id, provider, resource, **extra):
    return client.post(
        f"/api/projects/{atlas['id']}/resource-requests",
        headers=hdrs["alex"],
        json={"target_user_id": target_id, "provider": provider, "resource_identifier": resource, "justification": "Onboarding", **extra},
    )


def _review(client, hdrs, req_id, decision, note="", actor="kevin"):
    return client.post(
        f"/api/projects/resource-requests/{req_id}/review",
        headers=hdrs[actor],
        json={"decision": decision, "review_note": note},
    )


def test_us30_01_requests_appear_pending_in_it_queue(env):
    client, hdrs, ids, atlas = env
    wanted = [("jira", "ATLAS"), ("github", "Surge-Global-PPPM/Atlas"), ("github", "Surge-Global-PPPM/shared-ui")]
    for provider, resource in wanted:
        assert _request(client, hdrs, atlas, ids["daniel"], provider, resource).status_code == 201

    queue = client.get("/api/projects/resource-requests?status=pending", headers=hdrs["kevin"]).json()
    assert sorted((r["provider"], r["resource_identifier"]) for r in queue if r["target_user_id"] == ids["daniel"]) == sorted(wanted)


def test_us30_02_duplicate_pending_request_is_refused(env):
    client, hdrs, ids, atlas = env
    assert _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/Atlas").status_code == 201

    assert _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/Atlas").status_code == 409
    assert _request(client, hdrs, atlas, ids["daniel"], "github", " surge-global-pppm/atlas ").status_code == 409


def test_us30_03_request_for_non_member_is_refused(env):
    client, hdrs, ids, atlas = env
    assert _request(client, hdrs, atlas, ids["liam"], "jira", "ATLAS").status_code == 400


def test_us30_04_it_approves_github_and_jira_requests(env):
    # Approval half only: on main the PM types external_username; IT cannot record it (see findings).
    client, hdrs, ids, atlas = env
    gh = _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/Atlas")
    jira = _request(client, hdrs, atlas, ids["daniel"], "jira", "ATLAS")

    for req in (gh, jira):
        granted = _review(client, hdrs, req.json()["id"], "grant")
        assert granted.status_code == 200, granted.text
        assert granted.json()["status"] == "granted"
        assert granted.json()["reviewed_by_it_id"] == ids["kevin"]


def test_us30_06_reject_requires_reason_and_pm_sees_it(env):
    client, hdrs, ids, atlas = env
    req_id = _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/atlas-staging").json()["id"]

    assert _review(client, hdrs, req_id, "reject").status_code == 400
    assert _review(client, hdrs, req_id, "reject", "VPN account pending").status_code == 200

    alex_view = next(r for r in client.get("/api/projects/resource-requests", headers=hdrs["alex"]).json() if r["id"] == req_id)
    assert alex_view["status"] == "rejected"
    assert alex_view["review_note"] == "VPN account pending"


def test_us30_07_only_it_decides_and_refusals_are_recorded(env):
    client, hdrs, ids, atlas = env
    req_id = _request(client, hdrs, atlas, ids["daniel"], "jira", "ATLAS").json()["id"]

    for actor in ("alex", "amara"):
        assert _review(client, hdrs, req_id, "grant", actor=actor).status_code == 403

    denied = client.get("/api/security/audit-logs?event_type=rbac.denied", headers=hdrs["elena"]).json()
    for email in ("alex.rivera@surge.global", "amara.sen@surge.global"):
        assert any(log["actor_email"] == email and log["metadata_json"].get("request_id") == req_id for log in denied)


@pytest.mark.xfail(
    reason="US30-08 bug: a GitHub username already granted to Daniel is accepted for Maya (any case); "
    "no uniqueness check in projects/service.py request_resource_access or review_resource_access_request",
    strict=True,
)
def test_us30_08_tool_account_of_another_person_is_refused(env):
    client, hdrs, ids, atlas = env
    daniel_req = _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/Atlas", external_username="dokafor")
    assert _review(client, hdrs, daniel_req.json()["id"], "grant").status_code == 200

    maya_req = _request(client, hdrs, atlas, ids["maya"], "github", "Surge-Global-PPPM/Atlas", external_username="DOKAFOR")
    refused = maya_req.status_code >= 400 or _review(client, hdrs, maya_req.json()["id"], "grant").status_code >= 400
    assert refused


def test_us30_10_request_again_after_rejection_keeps_membership(env):
    client, hdrs, ids, atlas = env
    first = _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/atlas-staging").json()["id"]
    assert _review(client, hdrs, first, "reject", "VPN account pending").status_code == 200

    assert _request(client, hdrs, atlas, ids["daniel"], "github", "Surge-Global-PPPM/atlas-staging").status_code == 201
    members = client.get(f"/api/projects/{atlas['id']}/members", headers=hdrs["alex"]).json()
    assert any(m["user_id"] == ids["daniel"] for m in members)


@pytest.mark.xfail(
    reason="US29-06 bug: a GitHub URL is accepted as the repo on an access request "
    "(projects/schemas.py ResourceAccessRequestCreate.resource_identifier has no owner/name check)",
    strict=True,
)
def test_us29_06_github_url_is_refused_as_repo_name(env):
    client, hdrs, ids, atlas = env
    resp = _request(client, hdrs, atlas, ids["daniel"], "github", "https://github.com/Surge-Global-PPPM/Atlas")
    assert resp.status_code in (400, 422)
