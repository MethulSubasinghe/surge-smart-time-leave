from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.modules.identity.google_oauth import GoogleUserInfo, google_oauth_client

IT_MANAGER_EMAIL = "methulrs@gmail.com"


def configure_test_google_oauth() -> None:
    """Enables Google OAuth settings for tests without requiring external .env secrets."""
    settings = get_settings()
    settings.google_oauth_client_id = "test-google-client-id.apps.googleusercontent.com"
    settings.google_oauth_client_secret = "test-google-client-secret"
    settings.google_allowed_domains = ""
    settings.bootstrap_it_email = IT_MANAGER_EMAIL
    settings.bootstrap_hr_email = ""
    settings.bootstrap_hr_name = ""
    settings.bootstrap_intern_email = ""
    settings.bootstrap_intern_name = ""
    settings.bootstrap_leadership_email = ""
    settings.bootstrap_tech_manager_email = ""
    settings.seed_alex_rivera = True
    settings.jira_site_url = ""
    settings.jira_admin_email = ""
    settings.jira_api_token = ""
    settings.github_org_name = ""
    settings.github_api_token = ""


def google_sso_callback(
    client: TestClient,
    email: str,
    *,
    sub: str | None = None,
    email_verified: bool = True,
    hosted_domain: str | None = None,
):
    """Drives /api/auth/google/login -> /api/auth/google/callback with a mocked Google userinfo payload."""
    settings = get_settings()
    if not settings.google_oauth_client_id:
        settings.google_oauth_client_id = "test-google-client-id.apps.googleusercontent.com"
    if not settings.google_oauth_client_secret:
        settings.google_oauth_client_secret = "test-google-client-secret"
    start = client.get("/api/auth/google/login", follow_redirects=False)
    assert start.status_code == 302, start.text
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

    original_exchange = google_oauth_client.exchange_code_for_userinfo

    def _fake_exchange(_code: str) -> GoogleUserInfo:
        return GoogleUserInfo(
            sub=sub or f"google-sub-{email.strip().lower()}",
            email=email.strip().lower(),
            email_verified=email_verified,
            full_name=email.split("@")[0].replace(".", " ").title(),
            avatar_url="https://lh3.googleusercontent.com/a/test-avatar",
            hosted_domain=hosted_domain,
        )

    google_oauth_client.exchange_code_for_userinfo = _fake_exchange  # type: ignore[method-assign]
    try:
        return client.get(
            f"/api/auth/google/callback?code=mock-google-auth-code&state={state}",
            follow_redirects=False,
        )
    finally:
        google_oauth_client.exchange_code_for_userinfo = original_exchange  # type: ignore[method-assign]


def google_sso_login(
    client: TestClient,
    email: str,
    *,
    sub: str | None = None,
) -> dict:
    """Authenticates a user end-to-end via Google OAuth callback + single-use code exchange."""
    callback = google_sso_callback(client, email, sub=sub)
    assert callback.status_code == 302, callback.text
    qs = parse_qs(urlparse(callback.headers["location"]).query)
    assert "google_code" in qs, f"Google SSO failed: {qs}"
    exchange_code = qs["google_code"][0]

    exchange = client.post("/api/auth/google/exchange", json={"code": exchange_code})
    assert exchange.status_code == 200, exchange.text
    return exchange.json()
