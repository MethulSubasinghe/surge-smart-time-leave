import ssl
from typing import Generator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import JSON, create_engine, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Shared SQLAlchemy Declarative Base for all vertical domain modules."""


# Uses native PostgreSQL JSONB on hosted Postgres and JSON on SQLite for automated tests
JSONDocument = JSON().with_variant(JSONB(), "postgresql")


def normalize_database_url(raw_url: str) -> tuple[str, dict]:
    """
    Normalizes hosted PostgreSQL URLs (Neon, Supabase, RDS) for pg8000 + SSL,
    while keeping SQLite URLs working smoothly for local automated tests.
    """
    connect_args: dict = {}

    if raw_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        return raw_url, connect_args

    url = raw_url
    if url.startswith("postgres://"):
        url = "postgresql+pg8000://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+pg8000://" + url[len("postgresql://") :]

    parsed = urlsplit(url)
    query_pairs = dict(parse_qsl(parsed.query))
    sslmode = query_pairs.pop("sslmode", None)
    # Neon connection strings occasionally include channel_binding which pg8000 ignores/rejects
    query_pairs.pop("channel_binding", None)

    if sslmode and sslmode.lower() in {"require", "verify-ca", "verify-full"}:
        connect_args["ssl_context"] = ssl.create_default_context()

    cleaned_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query_pairs), parsed.fragment)
    )
    return cleaned_url, connect_args


def build_engine(database_url: str | None = None):
    url = database_url or get_settings().database_url
    normalized_url, connect_args = normalize_database_url(url)
    return create_engine(
        normalized_url,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def ensure_schema_columns(target_engine=None) -> None:
    """Safely adds newer columns to existing SQLite/Postgres tables without data loss."""
    eng = target_engine or engine
    inspector = inspect(eng)
    table_names = set(inspector.get_table_names())

    with eng.begin() as conn:
        if "identity_users" in table_names:
            cols = {col["name"] for col in inspector.get_columns("identity_users")}
            if "google_sub" not in cols:
                conn.execute(text("ALTER TABLE identity_users ADD COLUMN google_sub VARCHAR(128)"))
            if "avatar_url" not in cols:
                conn.execute(
                    text("ALTER TABLE identity_users ADD COLUMN avatar_url VARCHAR(500) NOT NULL DEFAULT ''")
                )
            if "auth_provider" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE identity_users ADD COLUMN auth_provider VARCHAR(32) NOT NULL DEFAULT 'google_sso'"
                    )
                )
            if "jira_site_linked" not in cols:
                conn.execute(
                    text("ALTER TABLE identity_users ADD COLUMN jira_site_linked BOOLEAN NOT NULL DEFAULT 0")
                )
            if "jira_account_id" not in cols:
                conn.execute(
                    text("ALTER TABLE identity_users ADD COLUMN jira_account_id VARCHAR(128) NOT NULL DEFAULT ''")
                )
            if "github_org_linked" not in cols:
                conn.execute(
                    text("ALTER TABLE identity_users ADD COLUMN github_org_linked BOOLEAN NOT NULL DEFAULT 0")
                )
            if "github_username" not in cols:
                conn.execute(
                    text("ALTER TABLE identity_users ADD COLUMN github_username VARCHAR(120) NOT NULL DEFAULT ''")
                )

        if "projects_projects" in table_names:
            pcols = {col["name"] for col in inspector.get_columns("projects_projects")}
            if "atlassian_team_name" not in pcols:
                conn.execute(
                    text(
                        "ALTER TABLE projects_projects ADD COLUMN atlassian_team_name VARCHAR(160) NOT NULL DEFAULT ''"
                    )
                )


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
