import ssl
from typing import Generator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import JSON, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Shared SQLAlchemy Declarative Base for all vertical domain modules."""


# Uses native PostgreSQL JSONB on hosted Postgres and JSON on SQLite for automated tests
JSONDocument = JSON().with_variant(JSONB(), "postgresql")

# Hosts reached without SSL: this machine and the Docker Compose database service
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db"}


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

    # An explicit sslmode (require, verify-*) keeps full certificate checking. Only a remote URL with
    # no sslmode (Heroku's DATABASE_URL, which needs SSL but can't carry a CA bundle) is encrypted
    # without checking the certificate.
    mode = (sslmode or ("disable" if parsed.hostname in _LOCAL_HOSTS else "unverified")).lower()
    if mode in {"require", "verify-ca", "verify-full"}:
        connect_args["ssl_context"] = ssl.create_default_context()
    elif mode in {"unverified", "prefer", "allow"}:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        connect_args["ssl_context"] = context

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


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
