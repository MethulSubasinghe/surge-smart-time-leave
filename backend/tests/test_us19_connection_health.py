"""US19 connection health and retry: what a person sees about each source, and what a failure must not touch."""

from datetime import timedelta

import pytest
from sqlalchemy import text
from test_integrations_webhooks import GH_SECRET, _commit, _gh, _push
from test_timesheets import FRI, MON, THU, TUE, add_line, lines_on, log, open_week
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, DANIEL, MAYA, NADIA, SARAH, env,
)
from test_us05_us06_us11_leave_requests import MON as LEAVE_DAY

from app.core.config import get_settings
from app.modules.integrations.models import ActivityLog, RecoveryAction, SyncErrorCode, SyncState
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.service import CALENDAR_MAX_BYTES
from app.modules.projects.models import ExternalIdentity
from app.modules.timesheets.models import TimesheetLine

PRIVATE = "Knee surgery follow-up"  # stands for a title, a file name and a database's own error text


def event(uid, day=TUE, start="14", end="15", title="NOVA client call", answer="ACCEPTED"):
    return "\r\n".join([
        "BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:20261201T000000Z", f"DTSTART:{day:%Y%m%d}T{start}0000",
        f"DTEND:{day:%Y%m%d}T{end}0000", f"SUMMARY:{title}", f"ATTENDEE;PARTSTAT={answer}:mailto:{MAYA}", "END:VEVENT"])


def cal(*events):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", *events, "END:VCALENDAR", ""]).encode()


def upload(env, data, who=MAYA):
    return env.client.post("/api/integrations/calendar/import", headers=env.h(who),
                           files={"file": (f"{PRIVATE}.ics", data, "text/calendar")})


def sources(env, who=MAYA, **params):
    resp = env.client.get("/api/integrations/sources/me", headers=env.h(who), params=params)
    assert resp.status_code == 200, resp.text
    return {s["source"]: s for s in resp.json()}


def health(source):
    return source["last_import_at"], source["last_attempt_at"], source["last_error_code"], source["recovery_action"]


def rows(env, model):
    """Every column of every row, as the database holds it now."""
    env.db.expire_all()
    columns = [c.name for c in model.__table__.columns]
    return sorted((tuple(getattr(r, c) for c in columns) for r in env.db.query(model)), key=str)


# ---------- Calendar file ----------


@pytest.mark.parametrize("data,status,code,action", [
    (PRIVATE.encode() + b"x" * CALENDAR_MAX_BYTES, 413, "file_too_large", "export_shorter_period"),
    (PRIVATE.encode(), 400, "not_a_calendar", "choose_ics_file"),
    (event("bare", title=PRIVATE).encode(), 400, "not_a_calendar", "choose_ics_file"),
])
def test_us19_refused_file_is_recorded_and_a_good_one_clears_it(env, data, status, code, action):
    assert health(sources(env)["calendar"]) == (None, None, None, None)
    refused = upload(env, data)
    assert refused.status_code == status
    after = env.client.get("/api/integrations/sources/me", headers=env.h(MAYA))
    last_import, attempt, error, recovery = health(sources(env)["calendar"])
    assert (last_import, error, recovery) == (None, code, action) and attempt
    assert rows(env, ActivityLog) == []
    for kept in (refused.text, after.text, str(rows(env, SyncState))):
        assert PRIVATE not in kept

    assert upload(env, cal(event("a"))).json()["imported"] == 1
    last_import, retried, error, recovery = health(sources(env)["calendar"])
    assert last_import == retried > attempt and (error, recovery) == (None, None)


def test_us19_import_that_breaks_half_way_changes_nothing_and_the_retry_adds_no_duplicates(env, monkeypatch, caplog):
    assert upload(env, cal(event("sure"), event("maybe", MON, title="Sync", answer="TENTATIVE"))).json()["imported"] == 2
    line, = lines_on(open_week(env.client, env.h(MAYA)), TUE)
    assert env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA),
                            json={"status": "confirmed"}).status_code == 200
    evidence, lines = rows(env, ActivityLog), rows(env, TimesheetLine)
    first_success = sources(env)["calendar"]["last_import_at"]

    # Changes a stored meeting, stores a new one, then the database refuses the second new one.
    second = cal(event("sure"), event("maybe", MON, title="Sync moved room", answer="ACCEPTED"),
                 event("new-1", THU, title=PRIVATE), event("new-2", FRI))
    add_activity = integrations_repo.add_activity

    def breaks(db, row):
        if row.external_event_id.split(":")[2] == "new-2":
            db.execute(text(f"SELECT '{PRIVATE}' FROM no_such_table"))
        add_activity(db, row)

    with monkeypatch.context() as broken:
        broken.setattr(integrations_repo, "add_activity", breaks)
        failed = upload(env, second)
    assert failed.status_code == 503
    assert PRIVATE not in failed.text + caplog.text and "no_such_table" not in failed.text + str(rows(env, SyncState))
    assert "calendar import failed" in caplog.text
    assert (rows(env, ActivityLog), rows(env, TimesheetLine)) == (evidence, lines)
    last_import, attempt, error, recovery = health(sources(env)["calendar"])
    assert (last_import, error, recovery) == (first_success, "unexpected", "try_again") and attempt > first_success

    counts = upload(env, second).json()
    assert (counts["imported"], counts["updated"], counts["unchanged"]) == (2, 1, 1)
    assert len(rows(env, ActivityLog)) == 4 and sources(env)["calendar"]["last_error_code"] is None
    # The answer to that import got lost, so the person sends the same file again.
    counts = upload(env, second).json()
    assert (counts["imported"], counts["updated"], counts["unchanged"]) == (0, 0, 4)
    assert len(rows(env, ActivityLog)) == 4
    after, = lines_on(open_week(env.client, env.h(MAYA)), TUE)
    assert after == {**line, "status": "confirmed"}


def test_us19_losing_to_a_simultaneous_import_is_recorded(env, monkeypatch, caplog):
    assert upload(env, cal(event("a", title=PRIVATE))).status_code == 200
    with monkeypatch.context() as blind:  # as if the other import had not committed yet
        blind.setattr(integrations_repo, "get_activity_by_external_id", lambda db, external_event_id: None)
        assert upload(env, cal(event("a", title=PRIVATE))).status_code == 409
    assert "calendar import failed: IntegrityError" in caplog.text and PRIVATE not in caplog.text
    last_import, _, error, recovery = health(sources(env)["calendar"])
    assert last_import and (error, recovery) == ("import_conflict", "try_again")
    assert upload(env, cal(event("a", title=PRIVATE))).json()["unchanged"] == 1


def test_us19_a_state_that_cannot_be_saved_does_not_hide_why_the_file_was_refused(env, monkeypatch):
    monkeypatch.setattr(integrations_repo, "get_sync_state", lambda db, **_: db.execute(text("SELECT 1 FROM no_such_table")))
    resp = upload(env, b"not a calendar")
    assert resp.status_code == 400 and resp.json() == {"detail": "File is not an iCalendar (.ics) calendar."}


def test_us19_switched_off_calendar_records_nothing_and_says_how_to_go_on(env):
    assert env.client.put("/api/auth/me/privacy", headers=env.h(MAYA), json={"calendar_enabled": False}).status_code == 200
    assert upload(env, cal(event("a"))).status_code == 409
    assert rows(env, SyncState) == [] and rows(env, ActivityLog) == []
    assert health(sources(env)["calendar"]) == (None, None, None, "turn_on_collection")


def test_us19_nul_bytes_in_a_file_are_not_stored(env):
    assert upload(env, cal(event("a\x00b", title="NOVA\x00 call"))).json()["imported"] == 1
    stored = env.db.query(ActivityLog).one()
    assert (stored.external_event_id.split(":")[2], stored.detail) == ("ab", "NOVA call")


def test_us19_imports_from_before_this_table_still_show(env):
    env.db.add(log(env.uid(MAYA), None, "meeting", TUE, "14:00", end="15:00", match_status="needs_project"))
    env.db.commit()
    last_import, *rest = health(sources(env)["calendar"])
    assert last_import and rest == [None, None, None]


# ---------- GitHub and Jira ----------


def test_us19_activity_from_github_comes_from_stored_evidence_and_silence_is_no_error(env, monkeypatch):
    monkeypatch.setattr(get_settings(), "github_webhook_secret", GH_SECRET)
    handle = env.db.query(ExternalIdentity).filter_by(user_id=env.uid(MAYA), provider="github").one().handle

    def push(sha, delivery):
        assert _gh(env.client, "push", _push("surge-global-pppm/nova", _commit(sha, username=handle)), delivery).status_code == 200
        return sources(env)["github"]

    assert health(sources(env)["github"]) == (None, None, None, None)  # linked, nothing yet: no error
    assert push("a" * 40, "d1")["last_import_at"]
    stored = env.db.query(ActivityLog).one()
    stored.created_at -= timedelta(days=90)
    env.db.commit()
    received, *rest = health(sources(env)["github"])
    assert received and rest == [None, None, None]  # three months of silence: still no error
    env.client.put("/api/auth/me/privacy", headers=env.h(MAYA), json={"github_enabled": False})
    off = push("b" * 40, "d2")  # discarded, so it leaves no trace here either
    assert health(off) == (received, None, None, "turn_on_collection") and off["enabled"] is False
    assert rows(env, SyncState) == []


@pytest.mark.parametrize("configured,action", [(True, "connect_account"), (False, "ask_it_to_link")])
def test_us19_a_tool_that_is_not_linked_says_what_to_do(env, monkeypatch, configured, action):
    for name in ("github_oauth_client_id", "github_oauth_client_secret"):
        monkeypatch.setattr(get_settings(), name, "test-only" if configured else "")
    github = sources(env, NADIA)["github"]
    assert (github["connected"], health(github)) == (False, (None, None, None, action))


# ---------- Who sees it ----------


def test_us19_only_the_person_sees_their_own_state(env):
    assert upload(env, b"broken").status_code == 400
    assert env.client.get("/api/integrations/sources/me").status_code == 401
    for other in (DANIEL, SARAH, NADIA, ALEX):  # colleague, manager, HR, project manager
        assert health(sources(env, other, user_id=env.uid(MAYA))["calendar"]) == (None, None, None, None)


def test_us19_answers_use_only_our_own_codes(env):
    assert upload(env, b"broken").status_code == 400
    calendar = sources(env)["calendar"]
    assert calendar["last_error_code"] in set(SyncErrorCode) and calendar["recovery_action"] in set(RecoveryAction)
    assert set(calendar) == {
        "source", "enabled", "fields_collected", "purpose", "last_import_at", "last_attempt_at", "last_error_code",
        "recovery_action", "has_demo_data", "connect_available", "connected", "handle", "live_calendar"}


# ---------- The rest of the app while the sources are down ----------


def test_us19_timesheet_and_leave_work_after_a_failed_import_and_without_github_or_jira(env):
    assert upload(env, b"broken").status_code == 400
    seen = sources(env)
    assert seen["calendar"]["last_error_code"] and not (seen["github"]["last_import_at"] or seen["jira"]["last_import_at"])

    sheet = open_week(env.client, env.h(MAYA))
    added = add_line(env.client, env.h(MAYA), sheet, MON, 2)
    assert added.status_code == 201, added.text
    sent = env.client.post(f"/api/timesheets/{sheet['id']}/submit", headers=env.h(MAYA), json={"acknowledge_under_cap": True})
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "submitted" and [ln["hours"] for ln in lines_on(sent.json(), MON)] == [2]
    assert env.request(MAYA, "annual", LEAVE_DAY)["status"] == "pending"
