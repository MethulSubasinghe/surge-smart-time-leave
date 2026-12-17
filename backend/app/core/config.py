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

    cookie_secure: bool = False
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    github_webhook_secret: str = ""
    jira_webhook_secret: str = ""
    demo_replay_base_url: str = "http://localhost:8000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
