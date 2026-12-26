"""Employees connect their own GitHub / Jira account (OAuth, mocked); IT approves without typing IDs."""

import json
import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from conftest import _auth, _login

from app.core.config import get_settings
from app.core.security import create_access_token, decode_access_token
from app.modules.identity.models import User
from app.modules.integrations import connect
from app.modules.projects.contracts import projects_contract
from app.modules.projects.repository import project_repo

DANIEL = "daniel.okafor@surge.global"
MAYA = "maya.fernando@surge.global"
FAKE_TOKEN = "gho_test-only-access-token-must-never-be-kept"
APP = "https://app.test"


@pytest.fixture()
def oauth(test_env, monkeypatch):
    """Test-only OAuth credentials and a fake provider that records every call."""
    client, SessionLocal = test_env
    for name in ("github_oauth_client_id", "github_oauth_client_secret",
                 "atlassian_oauth_client_id", "atlassian_oauth_client_secret"):
        monkeypatch.setattr(get_settings(), name, f"test-{name}")
    monkeypatch.setattr(get_settings(), "app_base_url", APP + "/")
    state = {
        "calls": [],
        "token": httpx.Response(200, json={"access_token": FAKE_TOKEN, "token_type": "bearer"}),
        "github_user": httpx.Response(200, json={"login": "DOkafor", "id": 123}),
        "jira_me": httpx.Response(200, json={"account_type": "atlassian", "account_id": "5b10ac8d82e05b22cc7d4ef5",
                                             "email": "Daniel.Okafor@Example.com", "account_status": "active"}),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(request)
        if request.url.path in ("/login/oauth/access_token", "/oauth/token"):
            return state["token"]
        if request.url.host == "api.github.com":
            return state["github_user"]
        return state["jira_me"]

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    return client, SessionLocal, state


def _start(client, hdrs, provider="github"):
    resp = client.post(f"/api/integrations/{provider}/connect", headers=hdrs)
    assert resp.status_code == 200, resp.text
    return parse_qs(urlsplit(resp.json()["authorize_url"]).query)["state"][0]


def _callback(client, provider="github", **params):
    resp = client.get(f"/api/integrations/{provider}/connect/callback", params=params, follow_redirects=False)
    assert resp.status_code == 303, resp.text
    return resp


def _linked(SessionLocal, user_id, provider="github"):
    db = SessionLocal()
    try:
        return projects_contract.get_linked_handle(db, user_id=user_id, provider=provider)
    finally:
        db.close()


def test_start_needs_login_config_and_a_known_tool(test_env, monkeypatch):
    client, _ = test_env
    hdrs = _auth(_login(client, DANIEL)["access_token"])
    assert client.post("/api/integrations/github/connect").status_code == 401
    assert client.post("/api/integrations/github/connect", headers=hdrs).status_code == 503  # nothing configured
    monkeypatch.setattr(get_settings(), "github_oauth_client_id", "test-id")
    assert client.post("/api/integrations/github/connect", headers=hdrs).status_code == 503  # secret still missing
    monkeypatch.setattr(get_settings(), "github_oauth_client_secret", "test-secret")
    assert client.post("/api/integrations/gitlab/connect", headers=hdrs).status_code == 404
    assert client.get("/api/integrations/gitlab/connect/callback", follow_redirects=False).status_code == 404

    resp = client.post("/api/integrations/github/connect", headers=hdrs)
    assert resp.status_code == 200
    url = urlsplit(resp.json()["authorize_url"])
    query = parse_qs(url.query, keep_blank_values=True)
    assert (url.netloc, url.path) == ("github.com", "/login/oauth/authorize")
    assert query["client_id"] == ["test-id"] and query["scope"] == [""] and query["allow_signup"] == ["false"]
    assert query["redirect_uri"] == ["http://localhost:5173/api/integrations/github/connect/callback"]
    cookie = resp.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/api/integrations" in cookie
    assert "Max-Age=600" in cookie and query["state"][0] not in cookie  # the nonce is inside the signed token


def test_jira_authorize_url(oauth):
    client, _, _ = oauth
    resp = client.post("/api/integrations/jira/connect", headers=_auth(_login(client, DANIEL)["access_token"]))
    url = urlsplit(resp.json()["authorize_url"])
    query = parse_qs(url.query)
    assert (url.netloc, url.path) == ("auth.atlassian.com", "/authorize")
    assert {k: v[0] for k, v in query.items() if k != "state"} == {
        "audience": "api.atlassian.com", "client_id": "test-atlassian_oauth_client_id", "scope": "read:me",
        "redirect_uri": f"{APP}/api/integrations/jira/connect/callback", "response_type": "code", "prompt": "consent",
    }


def test_state_must_match_the_cookie_of_this_browser(oauth):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    hdrs, daniel_id = _auth(daniel["access_token"]), daniel["user"]["id"]

    # No cookie at all
    resp = _callback(client, code="c", state="anything")
    assert resp.headers["location"] == f"{APP}/?connect_error=state"

    nonce = _start(client, hdrs)
    # Wrong state (also non-ASCII, which must not crash compare_digest); every failure clears the cookie
    for bad in ("not-the-nonce", "é" * 5, ""):
        _start(client, hdrs)
        resp = _callback(client, code="c", state=bad)
        assert resp.headers["location"] == f"{APP}/?connect_error=state"
        assert 'surge_connect_github=""' in resp.headers["set-cookie"] and "Max-Age=0" in resp.headers["set-cookie"]

    # Expired token, token for another tool, and a login access token in the cookie are all refused.
    # Each carries a live sid, so only the guard under test can refuse it.
    sid = decode_access_token(daniel["access_token"])["sid"]
    forged = {
        "expired": create_access_token(daniel_id, {"type": "oauth_connect", "provider": "github", "nonce": nonce,
                                                   "sid": sid}, expires_minutes=-1)[0],
        "other tool": create_access_token(daniel_id, {"type": "oauth_connect", "provider": "jira", "nonce": nonce, "sid": sid})[0],
        "access token": create_access_token(daniel_id, {"nonce": nonce, "provider": "github", "sid": sid})[0],
        "tampered": create_access_token(daniel_id, {"type": "oauth_connect", "provider": "github", "nonce": nonce})[0][:-2],
    }
    for token in forged.values():
        client.cookies.set(connect.cookie_name("github"), token, path="/api/integrations")
        resp = _callback(client, code="c", state=nonce)
        assert resp.headers["location"] == f"{APP}/?connect_error=state"

    assert state["calls"] == []  # nothing reached the provider
    assert _linked(SessionLocal, daniel_id) is None

    # Control: the same cookie plumbing with a genuine token does get through
    good = create_access_token(daniel_id, {"type": "oauth_connect", "provider": "github", "nonce": nonce, "sid": sid})[0]
    client.cookies.set(connect.cookie_name("github"), good, path="/api/integrations")
    assert _callback(client, code="c", state=nonce).headers["location"] == f"{APP}/?connected=github"


def test_connect_cookie_is_not_a_login_token(oauth):
    client, _, _ = oauth
    daniel = _login(client, DANIEL)
    _start(client, _auth(daniel["access_token"]))
    cookie = client.cookies.get(connect.cookie_name("github"))
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(cookie)  # it carries a live sid, so only the token-type guard stops it
    resp = client.get("/api/integrations/sources/me", headers=_auth(cookie))
    assert (resp.status_code, resp.json()["detail"]) == (401, "Invalid access token.")


def test_logout_before_callback_cancels_the_connect(oauth):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    hdrs = _auth(daniel["access_token"])
    nonce = _start(client, hdrs)
    assert client.post("/api/auth/logout", headers=hdrs).status_code == 200
    assert _callback(client, code="c", state=nonce).headers["location"] == f"{APP}/?connect_error=state"
    assert state["calls"] == []
    assert _linked(SessionLocal, daniel["user"]["id"]) is None


def test_denied_and_exchange_failures(oauth):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    hdrs, daniel_id = _auth(daniel["access_token"]), daniel["user"]["id"]

    nonce = _start(client, hdrs)
    resp = _callback(client, error="access_denied", error_description="The user said <b>no</b>", state=nonce)
    assert resp.headers["location"] == f"{APP}/?connect_error=denied"  # provider text is never echoed

    # GitHub answers a bad code with HTTP 200 and an error body
    state["token"] = httpx.Response(200, json={"error": "bad_verification_code", "error_description": "expired"})
    resp = _callback(client, code="bad", state=_start(client, hdrs))
    assert resp.headers["location"] == f"{APP}/?connect_error=exchange"

    for broken in (httpx.Response(500, text="boom"), httpx.Response(200, text="not json"),
                   httpx.Response(200, json=["a", "list"])):
        state["token"] = broken
        assert _callback(client, code="c", state=_start(client, hdrs)).headers["location"].endswith("connect_error=exchange")

    state["token"] = httpx.Response(200, json={"access_token": FAKE_TOKEN})
    state["github_user"] = httpx.Response(401, json={"message": "Bad credentials"})
    assert _callback(client, code="c", state=_start(client, hdrs)).headers["location"].endswith("connect_error=exchange")

    assert _linked(SessionLocal, daniel_id) is None


@pytest.mark.parametrize("me", [
    {"account_type": "atlassian", "account_id": "abc", "account_status": "inactive"},
    {"account_type": "app", "account_id": "abc", "account_status": "active"},
    {"account_type": "customer", "account_id": "abc", "account_status": "active"},
])
def test_jira_account_must_be_an_active_atlassian_account(oauth, me):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    state["jira_me"] = httpx.Response(200, json=me)
    resp = _callback(client, "jira", code="c", state=_start(client, _auth(daniel["access_token"]), "jira"))
    assert resp.headers["location"] == f"{APP}/?connect_error=inactive"
    assert _linked(SessionLocal, daniel["user"]["id"], "jira") is None


def test_github_success_links_audits_and_drops_the_token(oauth, caplog):
    client, SessionLocal, state = oauth
    caplog.set_level(logging.DEBUG)
    daniel = _login(client, DANIEL)
    hdrs, daniel_id = _auth(daniel["access_token"]), daniel["user"]["id"]

    resp = _callback(client, code="the-code", state=_start(client, hdrs))
    assert resp.headers["location"] == f"{APP}/?connected=github"
    assert "Max-Age=0" in resp.headers["set-cookie"]
    assert _linked(SessionLocal, daniel_id) == "dokafor"  # normalised like IT-typed handles

    token_call, user_call = state["calls"]
    assert token_call.headers["accept"] == "application/json"
    assert parse_qs(token_call.content.decode())["code"] == ["the-code"]
    assert user_call.headers["authorization"] == f"Bearer {FAKE_TOKEN}"

    lead = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    rows = client.get("/api/security/audit-logs?event_type=external_identity.self_connected", headers=lead).json()
    assert len(rows) == 1
    assert rows[0]["metadata_json"] | {"external_identity_id": None} == {
        "external_identity_id": None, "source": "self_connect", "provider": "github", "handle": "dokafor"}
    assert (rows[0]["actor_user_id"], rows[0]["target_user_id"]) == (daniel_id, daniel_id)
    everything = json.dumps(client.get("/api/security/audit-logs", headers=lead).json())
    assert FAKE_TOKEN not in everything and FAKE_TOKEN not in caplog.text

    # The employee sees it on their own sources; calendar is never "connectable"
    sources = {s["source"]: s for s in client.get("/api/integrations/sources/me", headers=hdrs).json()}
    assert (sources["github"]["connect_available"], sources["github"]["connected"], sources["github"]["handle"]) == (
        True, True, "dokafor")
    assert (sources["jira"]["connected"], sources["jira"]["handle"]) == (False, None)
    assert (sources["calendar"]["connect_available"], sources["calendar"]["connected"]) == (False, False)

    # Connecting the same account again is fine and adds no audit row
    assert _callback(client, code="c", state=_start(client, hdrs)).headers["location"].endswith("connected=github")
    assert len(client.get("/api/security/audit-logs?event_type=external_identity.self_connected", headers=lead).json()) == 1
    # A different GitHub account is refused as a mismatch, and the refusal is audited
    state["github_user"] = httpx.Response(200, json={"login": "Someone-Else"})
    assert _callback(client, code="c", state=_start(client, hdrs)).headers["location"].endswith("connect_error=mismatch")
    assert _linked(SessionLocal, daniel_id) == "dokafor"
    refused = client.get("/api/security/audit-logs?event_type=external_identity.self_connect_refused", headers=lead).json()
    assert [(r["status"], r["actor_user_id"], r["target_user_id"], r["metadata_json"]) for r in refused] == [
        ("denied", daniel_id, daniel_id,
         {"source": "self_connect", "provider": "github", "handle": "someone-else", "reason": "mismatch"})]


def test_jira_success_and_account_of_someone_else_is_taken(oauth):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    maya = _login(client, MAYA)

    resp = _callback(client, "jira", code="c", state=_start(client, _auth(daniel["access_token"]), "jira"))
    assert resp.headers["location"] == f"{APP}/?connected=jira"
    db = SessionLocal()
    try:
        # Atlassian also sends the email. It is not needed for matching, so it is not stored.
        assert projects_contract.find_user_by_external_handle(
            db, provider="jira", email="daniel.okafor@example.com") is None
    finally:
        db.close()

    # Maya authorises with Daniel's Atlassian account: refused, nothing changes
    resp = _callback(client, "jira", code="c", state=_start(client, _auth(maya["access_token"]), "jira"))
    assert resp.headers["location"] == f"{APP}/?connect_error=taken"
    assert _linked(SessionLocal, maya["user"]["id"], "jira") is None
    assert _linked(SessionLocal, daniel["user"]["id"], "jira") == "5b10ac8d82e05b22cc7d4ef5"
    lead = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    refused = client.get("/api/security/audit-logs?event_type=external_identity.self_connect_refused", headers=lead).json()
    assert [(r["status"], r["target_user_id"], r["metadata_json"]["reason"]) for r in refused] == [
        ("denied", maya["user"]["id"], "taken")]


def test_lost_race_is_taken_and_audited(oauth, monkeypatch):
    client, SessionLocal, _ = oauth
    daniel, maya = _login(client, DANIEL), _login(client, MAYA)
    _callback(client, code="c", state=_start(client, _auth(daniel["access_token"])))
    # Maya's check runs before Daniel's row is visible: the unique constraint is the last line of defence
    monkeypatch.setattr(project_repo, "find_identity_by_handle", lambda *a, **k: None)
    resp = _callback(client, code="c", state=_start(client, _auth(maya["access_token"])))
    assert resp.headers["location"] == f"{APP}/?connect_error=taken"
    assert _linked(SessionLocal, maya["user"]["id"]) is None
    lead = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    refused = client.get("/api/security/audit-logs?event_type=external_identity.self_connect_refused", headers=lead).json()
    assert [(r["target_user_id"], r["metadata_json"]["reason"]) for r in refused] == [(maya["user"]["id"], "taken")]


def test_deactivated_user_cannot_finish(oauth):
    client, SessionLocal, state = oauth
    daniel = _login(client, DANIEL)
    nonce = _start(client, _auth(daniel["access_token"]))
    db = SessionLocal()
    try:
        db.get(User, daniel["user"]["id"]).is_active = False
        db.commit()
    finally:
        db.close()
    assert _callback(client, code="c", state=nonce).headers["location"] == f"{APP}/?connect_error=user_inactive"
    assert state["calls"] == []


def test_it_approves_without_typing_and_person_is_told_to_connect(oauth):
    from test_access_requests import IT_EMAIL, _atlas_with_resources

    client, SessionLocal, _ = oauth
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    tech_hdrs = _auth(_login(client, "tech.manager@surge.global")["access_token"])
    it_hdrs = _auth(_login(client, IT_EMAIL)["access_token"])
    daniel = _login(client, DANIEL)
    daniel_hdrs, daniel_id = _auth(daniel["access_token"]), daniel["user"]["id"]
    atlas, res = _atlas_with_resources(client, alex_hdrs, tech_hdrs, [daniel_id])

    def review(ref, body):
        url = f"/api/projects/{atlas['id']}/access-requests"
        req = client.post(url, headers=alex_hdrs, json={"resource_id": res[ref], "target_user_id": daniel_id})
        if req.status_code == 409:  # still pending from an earlier refused review
            req = next(r for r in client.get(url, headers=alex_hdrs).json() if r["resource_id"] == res[ref])
        else:
            req = req.json()
        assert req["account_linked"] is (ref == "nova-staging")  # visible to IT before deciding
        return client.post(f"/api/access-requests/{req['id']}/review", headers=it_hdrs, json=body)

    # An email without the account is still a mistake worth flagging
    assert review("surge-global-pppm/nova", {"decision": "approve", "email": "d@example.com"}).status_code == 400
    approved = review("surge-global-pppm/nova", {"decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert (approved.json()["status"], approved.json()["account_linked"]) == ("approved", False)
    assert review("nova-staging", {"decision": "approve"}).json()["account_linked"] is True  # access-only kind

    notes = [n for n in client.get("/api/notifications", headers=daniel_hdrs).json()
             if n["event"] == "projects.account_connect_needed"]
    assert len(notes) == 1
    assert notes[0]["link"] == "account" and "Connect your GitHub account" in notes[0]["message"]
    assert notes[0]["ref_id"] == approved.json()["id"]

    # Once Daniel connects, the same request shows the account as linked
    _callback(client, code="c", state=_start(client, daniel_hdrs))
    queue = {r["id"]: r for r in client.get("/api/access-requests", headers=it_hdrs).json()}
    assert queue[approved.json()["id"]]["account_linked"] is True
