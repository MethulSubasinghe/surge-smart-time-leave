from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Surge Smart Time & Leave Assistant"
    environment: str = "development"

    database_url: str = "sqlite:///./surge_time_leave_dev.db"

    jwt_secret_key: str = "dev-only-change-me-in-production-surge-2026-secret-key"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    token_encryption_key: str = "dev-only-token-encryption-key-change-in-production"

    max_failed_login_attempts: int = 5
    account_lockout_minutes: int = 15

    # Pure Google SSO (OAuth 2.0 / OpenID Connect)
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    google_oauth_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    frontend_url: str = "http://localhost:5173"
    # Empty = allow personal Google accounts temporarily as business accounts.
    # Set to e.g. "surge.global" when Surge transitions to Google Workspace.
    google_allowed_domains: str = ""

    # Bootstrap Google emails for initial seeded accounts
    bootstrap_it_email: str = "methulr.surge@gmail.com"
    bootstrap_hr_email: str = ""
    bootstrap_hr_name: str = ""
    bootstrap_intern_email: str = ""
    bootstrap_intern_name: str = ""
    bootstrap_leadership_email: str = ""
    bootstrap_tech_manager_email: str = ""
    seed_alex_rivera: bool = True

    # Optional pre-configured company worktools (auto-connected on startup if DB has no connection yet)
    jira_site_url: str = ""
    jira_admin_email: str = ""
    jira_api_token: str = ""
    atlassian_org_id: str = ""
    github_org_name: str = ""
    github_api_token: str = ""

    # Per-employee Google Calendar OAuth
    google_calendar_redirect_uri: str = (
        "http://localhost:8000/api/integrations/calendars/google/callback"
    )

    # Timesheet submission policy (Fridays only by default; toggleable by IT/Leadership for demos)
    timesheet_friday_only_submission: bool = True

    enable_demo_login: bool = True
    seed_demo_data: bool = True

    cookie_secure: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def google_allowed_domain_list(self) -> list[str]:
        return [
            d.strip().lower().lstrip("@")
            for d in self.google_allowed_domains.split(",")
            if d.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
