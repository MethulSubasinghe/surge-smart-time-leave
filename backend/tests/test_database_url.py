import ssl

from app.core.database import normalize_database_url


def test_heroku_url_without_sslmode_is_encrypted_without_verification():
    url, args = normalize_database_url("postgres://u:p@ec2-1-2-3-4.compute-1.amazonaws.com:5432/d1")
    assert url.startswith("postgresql+pg8000://")
    ctx = args["ssl_context"]
    assert ctx.verify_mode == ssl.CERT_NONE and not ctx.check_hostname


def test_explicit_require_and_verify_full_check_the_certificate_and_drop_sslmode():
    for mode in ("require", "verify-full"):
        url, args = normalize_database_url(f"postgresql://u:p@ep-x.neon.tech/d?sslmode={mode}")
        assert "sslmode" not in url
        assert args["ssl_context"].verify_mode == ssl.CERT_REQUIRED and args["ssl_context"].check_hostname


def test_local_and_compose_hosts_and_disable_skip_ssl():
    for raw in (
        "postgresql://u:p@localhost/d",
        "postgresql://u:p@db:5432/surge",
        "postgresql://u:p@remote.example.com/d?sslmode=disable",
    ):
        assert "ssl_context" not in normalize_database_url(raw)[1]


def test_sqlite_unchanged():
    assert normalize_database_url("sqlite:///./x.db") == ("sqlite:///./x.db", {"check_same_thread": False})
