"""Single-container hosting: SPA fallback, webhook-only host gate, HTTPS redirect and security headers.

No lifespan runs (plain TestClient, not a context manager), so ENVIRONMENT=production does not trip the
start-up checks and nothing is created or seeded. The unsigned webhook posts are rejected before any query,
so the lazily opened session never connects.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app

HOOKS = "hooks.example.test"


@pytest.fixture()
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text('<!doctype html><div id="root"></div>')
    (root / "assets" / "app.js").write_text("console.log('spa')")
    (root / "surge-favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("outside-dist")
    return root


@pytest.fixture()
def make_client(monkeypatch):
    def make(**overrides) -> TestClient:
        settings = get_settings()
        overrides = {"github_webhook_secret": "test-only-webhook-secret", **overrides}
        for name, value in overrides.items():
            monkeypatch.setattr(settings, name, value)
        return TestClient(create_app())

    return make


def test_spa_fallback_assets_and_api_404(make_client, dist):
    client = make_client(frontend_dist_dir=str(dist))

    for path in ("/", "/index.html", "/timesheet", "/projects/12/members"):
        r = client.get(path)
        assert r.status_code == 200 and '<div id="root">' in r.text, path
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["cache-control"] == "no-cache"

    r = client.get("/assets/app.js")
    assert r.text == "console.log('spa')"
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "immutable" not in client.get("/surge-favicon.svg").headers.get("cache-control", "")

    r = client.head("/timesheet")
    assert r.status_code == 200 and r.content == b""
    assert client.get("/surge-favicon.svg").text == "<svg/>"
    assert client.get("/assets/missing.js").status_code == 404

    r = client.get("/api/does-not-exist")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    assert client.get("/api").status_code == 404
    assert client.get("/api/health").json()["status"] == "ok"


def test_spa_never_serves_files_outside_dist(make_client, dist):
    client = make_client(frontend_dist_dir=str(dist))
    # httpx collapses literal /../ before sending, so only paths that survive to the server are worth testing.
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt"):
        assert "outside-dist" not in client.get(path).text, path
    # Absolute URL: a relative "//etc/passwd" is read by httpx as host "etc". The route gets path "/etc/passwd",
    # and dist / "/etc/passwd" is the absolute /etc/passwd.
    assert "root:" not in client.get("http://testserver//etc/passwd").text


def test_no_spa_without_dist_setting(make_client, tmp_path):
    assert make_client().get("/timesheet").status_code == 404
    assert make_client(frontend_dist_dir=str(tmp_path / "missing")).get("/timesheet").status_code == 404


def test_webhook_host_answers_only_the_two_webhook_posts(make_client, dist):
    client = make_client(webhook_hosts=f"{HOOKS}, other-hooks.test", frontend_dist_dir=str(dist))

    for host in (HOOKS, f"{HOOKS}:443", HOOKS.upper()):
        blocked = [
            ("GET", "/"),
            ("GET", "/timesheet"),
            ("GET", "/docs"),
            ("GET", "/openapi.json"),
            ("GET", "/api/health"),
            ("POST", "/api/auth/login"),
            ("GET", "/api/integrations/github"),
            ("OPTIONS", "/api/integrations/github"),
            ("POST", "/api/integrations/github/extra"),
        ]
        for method, path in blocked:
            r = client.request(method, path, headers={"Host": host})
            assert r.status_code == 404, (host, method, path)
            assert '<div id="root">' not in r.text

        # Reaches the real handler, which rejects the unsigned delivery.
        assert client.post("/api/integrations/github", content=b"{}", headers={"Host": host}).status_code == 401
        assert client.post("/api/integrations/jira", content=b"{}", headers={"Host": host}).status_code in (401, 503)

    # The app host is not gated.
    assert client.get("/api/health", headers={"Host": "app.example.test"}).status_code == 200
    assert client.get("/docs", headers={"Host": "app.example.test"}).status_code == 200


def test_no_gate_when_setting_empty(make_client):
    assert make_client().get("/api/health", headers={"Host": HOOKS}).status_code == 200


def test_production_redirects_http_to_https_and_sets_hsts(make_client):
    client = make_client(environment="production")
    host = {"Host": "app.example.test"}

    r = client.get("/timesheet?week=2026-12-19", headers={**host, "X-Forwarded-Proto": "http"}, follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == "https://app.example.test/timesheet?week=2026-12-19"

    r = client.get("/api/health", headers={**host, "X-Forwarded-Proto": "https"})
    assert r.status_code == 200
    assert r.headers["strict-transport-security"].startswith("max-age=31536000")

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path, headers={**host, "X-Forwarded-Proto": "https"}).status_code == 404, path


def test_development_neither_redirects_nor_sends_hsts(make_client):
    r = make_client(environment="development").get(
        "/api/health", headers={"X-Forwarded-Proto": "http"}, follow_redirects=False
    )
    assert r.status_code == 200
    assert "strict-transport-security" not in r.headers


def test_security_headers_on_api_and_html(make_client, dist):
    client = make_client(frontend_dist_dir=str(dist))
    for path in ("/api/health", "/timesheet"):
        headers = client.get(path).headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
