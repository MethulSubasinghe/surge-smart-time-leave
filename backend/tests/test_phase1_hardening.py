"""Finish-plan Phase 1: session end, contract dates, privacy default, production guards, proxy IP, repo refs."""

import pytest
from conftest import _auth, _login
from fastapi.testclient import TestClient

import app.main as main_module
from app.core.config import Settings, check_production_settings
from app.core.security import create_access_token
from app.main import create_app
from app.modules.identity.models import User
from app.seed import DEFAULT_DEMO_PASSWORD

MAYA = "maya.fernando@surge.global"
STRONG_SECRET = "x" * 40


def _me(client, token: str) -> int:
    return client.get("/api/auth/me", headers=_auth(token)).status_code


# ---------- US01-06 / NFR-03: sign-out ends the session ----------


def test_logout_rejects_the_old_access_token_with_or_without_the_cookie(test_env):
    client, _ = test_env

    # Browser shape: bearer + refresh cookie
    token = _login(client, MAYA)["access_token"]
    assert _me(client, token) == 200
    assert client.post("/api/auth/logout", headers=_auth(token)).status_code == 200
    assert _me(client, token) == 401

    # Bearer only (cookie lost): the access token's own session still ends
    token = _login(client, MAYA)["access_token"]
    client.cookies.clear()
    assert client.post("/api/auth/logout", headers=_auth(token)).status_code == 200
    assert _me(client, token) == 401

    # Cookie only (no bearer): revoking the refresh row ends the access token too
    token = _login(client, MAYA)["access_token"]
    assert client.post("/api/auth/logout").status_code == 200
    assert _me(client, token) == 401


def test_logout_all_and_password_change_end_every_device(test_env):
    client, _ = test_env
    laptop = _login(client, MAYA)["access_token"]
    phone = _login(client, MAYA)["access_token"]
    assert client.post("/api/auth/logout-all", headers=_auth(phone)).status_code == 200
    assert _me(client, laptop) == 401
    assert _me(client, phone) == 401

    laptop = _login(client, MAYA)["access_token"]
    phone = _login(client, MAYA)["access_token"]
    changed = client.put(
        "/api/auth/me/password",
        headers=_auth(phone),
        json={"current_password": DEFAULT_DEMO_PASSWORD, "new_password": "Fresh#Surge2027pw"},
    )
    assert changed.status_code == 200, changed.text
    assert _me(client, laptop) == 401
    assert _me(client, phone) == 401


def test_revoking_one_session_ends_only_that_device(test_env):
    client, _ = test_env
    laptop = _login(client, MAYA)["access_token"]
    phone = _login(client, MAYA)["access_token"]  # the cookie jar now holds the phone's refresh token
    sessions = client.get("/api/auth/me/sessions", headers=_auth(phone)).json()
    laptop_session = next(s for s in sessions if not s["is_current"])
    assert client.delete(f"/api/auth/me/sessions/{laptop_session['id']}", headers=_auth(phone)).status_code == 200
    assert _me(client, laptop) == 401
    assert _me(client, phone) == 200


def test_refresh_uses_the_httponly_cookie_and_keeps_the_session(test_env):
    client, _ = test_env
    old_access = _login(client, MAYA)["access_token"]
    assert "surge_refresh_token" in client.cookies

    refreshed = client.post("/api/auth/refresh")  # no body: the frontend relies on the cookie alone
    assert refreshed.status_code == 200, refreshed.text
    new_access = refreshed.json()["access_token"]
    assert _me(client, new_access) == 200
    assert _me(client, old_access) == 200  # rotation keeps the session (same family) alive


def test_access_token_without_session_claim_is_rejected(test_env):
    client, _ = test_env
    user_id = _login(client, MAYA)["user"]["id"]
    legacy, _ = create_access_token(subject=user_id)
    assert _me(client, legacy) == 401


# ---------- US02-06: contract dates ----------


def _onboard(client, hr_headers, **overrides):
    body = {
        "email": "new.joiner@surge.global",
        "full_name": "Ari Newman",
        "role": "employee",
        "department_code": "technology",
        "employment_type": "full_time",
        "reason": "Q1 hiring plan",
        **overrides,
    }
    return client.post("/api/account-requests/onboarding", headers=hr_headers, json=body)


def test_onboarding_contract_dates(test_env):
    client, _ = test_env
    hr = _auth(_login(client, "hr.manager@surge.global")["access_token"])

    backwards = _onboard(client, hr, contract_start_date="2027-02-01", contract_end_date="2027-01-31")
    assert backwards.status_code == 422
    assert "before the start" in backwards.text

    for kind in ("intern", "consultant"):
        missing_end = _onboard(client, hr, employment_type=kind, contract_start_date="2027-01-04")
        assert missing_end.status_code == 422, kind
        assert "fixed-term" in missing_end.text

    assert _onboard(client, hr).status_code == 201  # full-time may leave both dates open
    assert _onboard(
        client, hr, email="new.intern@surge.global", employment_type="intern",
        contract_start_date="2027-01-04", contract_end_date="2027-07-02",
    ).status_code == 201


def test_user_update_checks_contract_dates_on_the_merged_record(test_env):
    client, _ = test_env
    hr = _auth(_login(client, "hr.manager@surge.global")["access_token"])
    users = client.get("/api/users", headers=hr).json()
    maya_id = next(u["id"] for u in users if u["email"] == MAYA)  # intern, starts 2026-09-01
    daniel_id = next(u["id"] for u in users if u["email"] == "daniel.okafor@surge.global")  # full-time, no end

    # Only the end date is sent; it precedes the stored start date
    backwards = client.patch(f"/api/users/{maya_id}", headers=hr, json={"contract_end_date": "2026-08-01"})
    assert backwards.status_code == 422
    assert "before the start" in backwards.text

    # Becoming a consultant needs an end date as well
    no_end = client.patch(f"/api/users/{daniel_id}", headers=hr, json={"employment_type": "consultant"})
    assert no_end.status_code == 422
    ok = client.patch(
        f"/api/users/{daniel_id}", headers=hr,
        json={"employment_type": "consultant", "contract_end_date": "2027-06-30"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["contract_end_date"] == "2027-06-30"


def test_renaming_a_fixed_term_user_with_a_missing_date_is_allowed(test_env):
    client, session_local = test_env
    hr = _auth(_login(client, "hr.manager@surge.global")["access_token"])
    with session_local() as db:  # legacy record: an intern stored before end dates were required
        maya = db.query(User).filter(User.email == MAYA).one()
        maya.contract_end_date = None
        db.commit()
        maya_id = maya.id

    renamed = client.patch(f"/api/users/{maya_id}", headers=hr, json={"full_name": "Maya Fernando-Silva"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["full_name"] == "Maya Fernando-Silva"
    # Touching a contract field still runs the check on the merged record
    still_checked = client.patch(f"/api/users/{maya_id}", headers=hr, json={"contract_start_date": "2026-09-01"})
    assert still_checked.status_code == 422


# ---------- US15-01 / NFR-09: titles not shared by default ----------


def test_share_titles_with_manager_is_off_for_a_fresh_user(test_env):
    client, _ = test_env
    token = _login(client, "rohan.dias@surge.global")["access_token"]
    privacy = client.get("/api/auth/me", headers=_auth(token)).json()["privacy"]
    assert privacy["share_activity_titles_with_manager"] is False


# ---------- Hosting safety ----------


def _settings(**overrides) -> Settings:
    defaults = Settings.model_fields
    values = {
        "environment": "development",
        "jwt_secret_key": defaults["jwt_secret_key"].default,
        "token_encryption_key": defaults["token_encryption_key"].default,
        "enable_demo_login": True,
        "cookie_secure": False,
        "database_url": defaults["database_url"].default,
        "seed_demo_data": True,
        "demo_seed_password": defaults["demo_seed_password"].default,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def test_production_refuses_default_or_short_secrets_and_demo_login():
    check_production_settings(_settings())  # development keeps its defaults

    with pytest.raises(RuntimeError) as defaults:
        check_production_settings(_settings(environment="production"))
    for name in ("JWT_SECRET_KEY", "TOKEN_ENCRYPTION_KEY", "ENABLE_DEMO_LOGIN", "COOKIE_SECURE", "DATABASE_URL",
                 "DEMO_SEED_PASSWORD"):
        assert name in str(defaults.value)

    safe = {
        "environment": "production", "jwt_secret_key": STRONG_SECRET, "token_encryption_key": "y" * 40,
        "enable_demo_login": False, "cookie_secure": True, "database_url": "postgresql://u:p@db/surge",
        "demo_seed_password": "Private#Seed2027pw",
    }
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        check_production_settings(_settings(**{**safe, "environment": "Production", "jwt_secret_key": "short"}))

    check_production_settings(_settings(**safe))
    # The default seed password is fine once seeding is off
    check_production_settings(_settings(**{**safe, "seed_demo_data": False, "demo_seed_password": "SurgeGlobal2026!"}))


def test_app_start_up_runs_the_production_guard(monkeypatch):
    monkeypatch.setattr(main_module, "get_settings", lambda: _settings(environment="production"))
    with pytest.raises(RuntimeError, match="ENVIRONMENT=production"):
        with TestClient(create_app()):
            pass


def test_audit_ip_is_the_hop_our_proxy_appended(test_env):
    client, _ = test_env
    resp = client.post(
        "/api/auth/login",
        json={"email": MAYA, "password": DEFAULT_DEMO_PASSWORD},
        headers={"X-Forwarded-For": "6.6.6.6, 203.0.113.9"},  # client-supplied, then proxy-appended
    )
    assert resp.status_code == 200
    sessions = client.get("/api/auth/me/sessions", headers=_auth(resp.json()["access_token"])).json()
    assert [s["ip_address"] for s in sessions] == ["203.0.113.9"]


# ---------- Repo refs ----------


def test_github_repo_ref_drops_trailing_dot_git(test_env):
    client, _ = test_env
    lead = _auth(_login(client, "elena.vance@surge.global")["access_token"])
    alex = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    nova = next(p for p in client.get("/api/projects", headers=lead).json() if p["code"] == "TECH-NOVA")
    url = f"/api/projects/{nova['id']}/resources"

    created = client.post(url, headers=alex, json={"kind": "github_repo", "ref": "Surge/Nova-API.git"})
    assert created.status_code == 201, created.text
    assert created.json()["ref"] == "surge/nova-api"
    dup = client.post(url, headers=alex, json={"kind": "github_repo", "ref": "surge/nova-api"})
    assert dup.status_code == 409
