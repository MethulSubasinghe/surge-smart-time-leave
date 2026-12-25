import os

# Before any app import: app.core.database builds its engine at import, and TestClient runs the lifespan on it.
# Without this every test process creates and seeds ./surge_time_leave_dev.db, and parallel ones race.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SEED_DEMO_DATA"] = "false"

import bcrypt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import close_all_sessions, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, build_engine, get_db
from app.main import create_app
from app.seed import DEFAULT_DEMO_PASSWORD, seed_surge_organization

# Cheapest bcrypt cost, in tests only: cost 12 dominates the run time.
_gensalt = bcrypt.gensalt
bcrypt.gensalt = lambda rounds=12, prefix=b"2b": _gensalt(4, prefix)

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
assert TEST_DATABASE_URL or not os.environ.get("CI"), "CI must run on PostgreSQL, not fall back to SQLite"


def _postgres_engine():
    """A schema per xdist worker, dropped and recreated per test. Point it at a throwaway database only."""
    schema = f"test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
    engine = build_engine(TEST_DATABASE_URL)

    @event.listens_for(engine, "connect", insert=True)
    def use_schema(dbapi_connection, _record):
        autocommit = dbapi_connection.autocommit
        dbapi_connection.autocommit = True  # a SET inside a transaction is undone by its rollback
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET search_path TO {schema}")
        cursor.close()
        dbapi_connection.autocommit = autocommit

    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    return engine


@pytest.fixture()
def test_env():
    if TEST_DATABASE_URL:
        engine = _postgres_engine()
    else:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    Base.metadata.create_all(bind=engine)

    db = TestingSessionLocal()
    seed_surge_organization(db)
    db.close()

    app = create_app()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, TestingSessionLocal

    close_all_sessions()  # a session a test left open would block the next DROP SCHEMA on PostgreSQL
    engine.dispose()


def _login(client: TestClient, email: str, password: str = DEFAULT_DEMO_PASSWORD) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
