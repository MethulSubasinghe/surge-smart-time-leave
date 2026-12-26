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

    enable_demo_login: bool = True
    seed_demo_data: bool = True
    demo_seed_password: str = "SurgeGlobal2026!"

    cookie_secure: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    github_webhook_secret: str = ""
    jira_webhook_secret: str = ""
    demo_replay_base_url: str = "http://localhost:8000"

    # Public origin of the app (dev: Vite proxies /api to :8000); OAuth callbacks and post-connect redirects use it.
    app_base_url: str = "http://localhost:5173"
    # "Connect GitHub / Jira": a provider is offered only when both its id and secret are set.
    github_oauth_client_id: str = ""
    github_oauth_client_secret: str = ""
    atlassian_oauth_client_id: str = ""
    atlassian_oauth_client_secret: str = ""
    # "Connect Google Calendar" (US34), same rule.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""

    # Hosting: hosts that only accept the two signed webhook POSTs, and the built React app to serve.
    webhook_hosts: str = ""
    frontend_dist_dir: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def check_production_settings(settings: Settings) -> None:
    """Refuse to start a production server with development secrets, demo shortcuts or local-only storage."""
    if settings.environment.lower() != "production":
        return
    problems = [
        f"{name.upper()} must be set to a fresh secret of at least 32 characters"
        for name in ("jwt_secret_key", "token_encryption_key")
        if getattr(settings, name) == Settings.model_fields[name].default
        or getattr(settings, name).startswith("replace-with")  # the .env.example placeholders
        or len(getattr(settings, name)) < 32
    ]
    if settings.enable_demo_login:
        problems.append("ENABLE_DEMO_LOGIN must be false")
    if not settings.cookie_secure:
        problems.append("COOKIE_SECURE must be true")
    if settings.database_url.startswith("sqlite"):
        problems.append("DATABASE_URL must point to PostgreSQL, not SQLite")
    if settings.seed_demo_data and settings.demo_seed_password == Settings.model_fields["demo_seed_password"].default:
        problems.append("DEMO_SEED_PASSWORD must be set to a private password while SEED_DEMO_DATA is true")
    if problems:
        raise RuntimeError("Refusing to start with ENVIRONMENT=production: " + "; ".join(problems) + ".")


@lru_cache
def get_settings() -> Settings:
    return Settings()
