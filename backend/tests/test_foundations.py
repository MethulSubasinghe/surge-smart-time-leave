import icalendar

from app.core.config import Settings
from app.modules.identity.contracts import identity_contract
from conftest import _login


def test_webhook_and_replay_settings_defaults(monkeypatch):
    for name in ("GITHUB_WEBHOOK_SECRET", "JIRA_WEBHOOK_SECRET", "DEMO_REPLAY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert settings.github_webhook_secret == ""
    assert settings.jira_webhook_secret == ""
    assert settings.demo_replay_base_url == "http://localhost:8000"


def test_user_summary_is_it_and_is_hr(test_env):
    client, SessionLocal = test_env
    it_id = _login(client, "it.manager@surge.global")["user"]["id"]
    hr_id = _login(client, "hr.manager@surge.global")["user"]["id"]

    db = SessionLocal()
    try:
        it_user = identity_contract.get_user_summary(db, it_id)
        hr_user = identity_contract.get_user_summary(db, hr_id)
    finally:
        db.close()

    assert it_user.is_it and not it_user.is_hr
    assert hr_user.is_hr and not hr_user.is_it


def test_icalendar_major_version():
    assert icalendar.__version__.startswith("7")
