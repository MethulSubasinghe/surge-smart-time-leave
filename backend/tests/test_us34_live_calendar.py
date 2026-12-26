"""US34 live Google Calendar against a fake Google, and meetings that move (files and Google share the rules)."""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm.session import _sessions
from test_connect_accounts import APP, _callback, _start
from test_timesheets import MON, THU, TUE, WED, WEEK, add_line, at, lines_on, open_week
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, DANIEL, ELENA, MAYA, NADIA, SARAH, _deactivate, env, needs_postgres,
)
from test_us19_connection_health import cal, sources, upload

from app.core.config import get_settings
from app.core.events import event_bus
from app.core.security import decrypt_secret
from app.modules.identity.models import SecurityAuditLog, User, UserPrivacySetting
from app.modules.integrations import google_calendar, service
from app.modules.integrations.calendar_events import from_google
from app.modules.integrations.contracts import integrations_contract
from app.modules.integrations.models import ActivityLog, CalendarConnection, CalendarEventLink, SyncState
from app.modules.projects.models import Project, ProjectMembership
from app.modules.timesheets.models import TimesheetLine
from app.modules.timesheets.repository import timesheet_repo

BEFORE = WEEK - timedelta(days=7)  # the week before WEEK
OLD_TUE = BEFORE + timedelta(days=3)
REFRESH, ACCESS, CODE = "1//test-refresh-token", "ya29.test-access-token", "4/test-code"
SECRETS = (REFRESH, ACCESS, CODE, "test-google-client-secret", "sync-token-")
PROVIDER_TEXT = "Provider words that nobody may see"
TITLE = "NOVA client call"
SYNC, CONNECTION = "/api/integrations/google/sync", "/api/integrations/google/connection"


# ---------- Moved meetings in files ----------


def vevent(uid, day=TUE, start="14:00", end="15:00", *, title=TITLE, answer="ACCEPTED", extra=()):
    def stamp(t):
        return f"{day:%Y%m%d}T{t.replace(':', '')}00"

    return "\r\n".join([
        "BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:20261201T000000Z", f"DTSTART:{stamp(start)}", f"DTEND:{stamp(end)}",
        f"SUMMARY:{title}", f"ATTENDEE;PARTSTAT={answer}:mailto:{MAYA}", *extra, "END:VEVENT"])


def imported(env, *events):
    resp = upload(env, cal(*events))
    assert resp.status_code == 200, resp.text
    return {k: v for k, v in resp.json().items() if v}


def meetings(env):
    env.db.expire_all()
    return env.db.query(ActivityLog).filter_by(source="calendar").order_by(ActivityLog.occurred_at).all()


def when(row):
    return tuple(t.replace(tzinfo=timezone.utc) for t in (row.occurred_at, row.ends_at))


def slot(day, start="14:00", end="15:00"):
    return at(day, start), at(day, end)


def suggested(env, day, week=WEEK):
    return [ln["hours"] for ln in lines_on(open_week(env.client, env.h(MAYA), week), day)]


def confirm(env, day, week=WEEK, **body):
    line, = lines_on(open_week(env.client, env.h(MAYA), week), day)
    resp = env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json=body or {"status": "confirmed"})
    assert resp.status_code == 200, resp.text


def lines(env):
    env.db.expire_all()
    return sorted((ln.id, ln.day, ln.hours, ln.status, ln.project_id, str(ln.evidence_ids)) for ln in env.db.query(TimesheetLine))


def old_row(env, uid, day, start="14:00", end="15:00", *, status="needs_project", project_id=None, key=None):
    row = ActivityLog(
        source="calendar", external_event_id=key or f"calendar:{env.uid(MAYA)}:{uid}:{at(day, start).isoformat()}",
        event_type="meeting", occurred_at=at(day, start), ends_at=at(day, end), response="accepted", detail=TITLE,
        user_id=env.uid(MAYA), project_id=project_id, match_status=status)
    env.db.add(row)
    env.db.commit()
    return row.id


def nova(env):
    return env.db.query(Project).filter_by(code="TECH-NOVA").one()


def test_us16_a_moved_meeting_is_suggested_once_at_its_new_time(env):
    assert imported(env, vevent("m")) == {"imported": 1}
    assert suggested(env, TUE) == [1]
    assert imported(env, vevent("m", THU, "10:00", "12:00")) == {"updated": 1}
    assert [when(r) for r in meetings(env)] == [slot(THU, "10:00", "12:00")]
    assert (suggested(env, TUE), suggested(env, THU)) == ([], [2])
    assert imported(env, vevent("m", THU, "10:00", "12:00")) == {"unchanged": 1}


def test_us16_a_dismissed_meeting_stays_dismissed_when_it_moves(env):
    imported(env, vevent("m"))
    row, = meetings(env)
    env.client.post(f"/api/integrations/evidence/{row.id}/assign", headers=env.h(MAYA), json={"dismiss": True})
    assert imported(env, vevent("m", THU)) == {"updated": 1}
    row, = meetings(env)
    assert (when(row), row.match_status) == (slot(THU), "dismissed")
    assert suggested(env, THU) == []


def test_us16_the_chosen_project_stays_only_where_the_person_was_a_member(env):
    imported(env, vevent("m", title="Sync"))
    row, = meetings(env)
    assert env.client.post(f"/api/integrations/evidence/{row.id}/assign", headers=env.h(MAYA),
                           json={"project_id": nova(env).id}).status_code == 200
    imported(env, vevent("m", THU, title="Sync"))
    row, = meetings(env)
    assert (row.match_status, row.project_id) == ("matched", nova(env).id)
    env.db.query(ProjectMembership).filter_by(user_id=env.uid(MAYA)).update({"start_date": TUE})
    env.db.commit()
    imported(env, vevent("m", MON, title="Sync"))
    row, = meetings(env)
    assert (when(row), row.match_status, row.project_id) == (slot(MON), "needs_project", None)


def test_us16_a_confirmed_meeting_that_moves_to_another_week_is_not_suggested_again(env):
    imported(env, vevent("m", OLD_TUE), vevent("jira-time", WED, title="NOVA other"))
    confirm(env, OLD_TUE, BEFORE)
    before = lines(env)
    imported(env, vevent("m", TUE))
    sheet = open_week(env.client, env.h(MAYA))
    assert lines_on(sheet, TUE) == [] and sheet["evidence_notes"][meetings(env)[0].id] == "covered"
    assert suggested(env, WED) == [1]
    assert set(before) <= set(lines(env))
    assert suggested(env, OLD_TUE, BEFORE) == [1]  # the confirmed line is still there


def test_us16_opening_a_week_reads_the_other_weeks_once(env, monkeypatch):
    calls, real = [], timesheet_repo.list_answered_elsewhere
    monkeypatch.setattr(timesheet_repo, "list_answered_elsewhere", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    open_week(env.client, env.h(MAYA))
    assert len(calls) == 1


def test_us16_old_rows_of_someone_else_or_another_source_are_not_taken_over(env):
    key = f"calendar:{env.uid(MAYA)}:m:"
    other, commit = (old_row(env, "m", d, key=key + at(d, "14:00").isoformat()) for d in (MON, WED))
    env.db.get(ActivityLog, other).user_id = env.uid(DANIEL)
    env.db.get(ActivityLog, commit).source = "github"
    env.db.commit()
    assert imported(env, vevent("m", THU)) == {"imported": 1}
    env.db.expire_all()
    assert [(when(r), r.response) for r in (env.db.get(ActivityLog, other), env.db.get(ActivityLog, commit))] == [
        (slot(MON), "accepted"), (slot(WED), "accepted")]


def test_us16_a_meeting_submitted_or_removed_in_one_week(env):
    imported(env, vevent("sent", OLD_TUE), vevent("removed", BEFORE + timedelta(days=4)))
    confirm(env, BEFORE + timedelta(days=4), BEFORE, status="removed")
    sheet = open_week(env.client, env.h(MAYA), BEFORE)
    sent = env.client.post(f"/api/timesheets/{sheet['id']}/submit", headers=env.h(MAYA), json={"acknowledge_under_cap": True})
    assert sent.status_code == 200, sent.text
    before = lines(env)
    imported(env, vevent("sent", TUE), vevent("removed", THU))
    assert suggested(env, TUE) == []  # its hours were submitted
    assert suggested(env, THU) == [1]  # it never counted, so the new time is a new question
    assert set(before) <= set(lines(env))
    assert open_week(env.client, env.h(MAYA), BEFORE)["status"] == "submitted"


def test_us16_a_row_with_the_old_identity_is_taken_over(env):
    kept = old_row(env, "a:b_%", TUE, status="matched", project_id=nova(env).id)
    # Same beginning, other meetings: a longer UID, and one that only a wildcard would match.
    others = [old_row(env, "a:b_%:2", MON), old_row(env, "a:bXY", MON)]
    assert imported(env, vevent("a:b_%", THU)) == {"updated": 1}
    rows = {r.id: r for r in meetings(env)}
    assert len(rows) == 3 and when(rows[kept]) == slot(THU)
    assert rows[kept].external_event_id == f"calendar:{env.uid(MAYA)}:a:b_%:once"
    assert all(rows[i].response == "accepted" and when(rows[i]) == slot(MON) for i in others)


def test_us16_several_old_rows_leave_the_one_at_the_current_start(env):
    first, second = old_row(env, "m", MON, status="matched", project_id=nova(env).id), old_row(env, "m", THU)
    dismissed = old_row(env, "m", WED, status="dismissed")
    imported(env, vevent("m", THU))
    rows = {r.id: r for r in meetings(env)}
    assert {i: r.response for i, r in rows.items()} == {first: "cancelled", second: "accepted", dismissed: "accepted"}
    assert rows[second].external_event_id.endswith(":m:once") and rows[dismissed].match_status == "dismissed"
    assert (suggested(env, MON), suggested(env, THU)) == ([], [1])
    assert imported(env, vevent("m", THU)) == {"unchanged": 1}


def test_us16_occurrences_of_a_series_move_one_by_one(env):
    series = vevent("s", MON, "09:00", "10:00", extra=["RRULE:FREQ=DAILY;COUNT=3"])

    def change(original, day, start, end):
        return vevent("s", day, start, end, extra=[f"RECURRENCE-ID:{original:%Y%m%d}T090000"])

    assert imported(env, series, change(TUE, TUE, "11:00", "12:00")) == {"imported": 2}
    assert imported(env, series, change(TUE, WED, "13:00", "14:00")) == {"unchanged": 1, "updated": 1}
    assert [when(r) for r in meetings(env)] == [slot(MON, "09:00", "10:00"), slot(WED, "13:00", "14:00")]
    # The first occurrence itself moves: the series still says Monday 09:00, the change wins, whatever the order.
    for order in ((series, change(MON, THU, "09:00", "10:00")), (change(MON, THU, "09:00", "10:00"), series)):
        imported(env, *order)
        assert [when(r) for r in meetings(env)] == [slot(WED, "13:00", "14:00"), slot(THU, "09:00", "10:00")]


def test_us16_old_rows_of_a_moved_occurrence(env):
    original, moved = old_row(env, "s", MON, "09:00", "10:00"), old_row(env, "s", TUE, "11:00", "12:00")
    other = old_row(env, "s", WED, "09:00", "10:00")
    imported(env, vevent("s", TUE, "11:00", "12:00", extra=[f"RECURRENCE-ID:{MON:%Y%m%d}T090000"]))
    assert {r.id: r.response for r in meetings(env)} == {original: "cancelled", moved: "accepted", other: "accepted"}


def test_us16_events_that_share_a_uid_without_saying_why_all_stay(env):
    events = vevent("same", MON), vevent("same", TUE)
    assert imported(env, *events) == {"imported": 2}
    assert imported(env, *events) == {"unchanged": 2}


def test_us16_a_meeting_that_becomes_all_day_is_no_longer_suggested(env):
    imported(env, vevent("m"))
    whole_day = vevent("m").replace(f"DTSTART:{TUE:%Y%m%d}T140000", f"DTSTART;VALUE=DATE:{TUE:%Y%m%d}").replace(
        f"DTEND:{TUE:%Y%m%d}T150000", f"DTEND;VALUE=DATE:{WED:%Y%m%d}")
    assert imported(env, whole_day) == {"updated": 1}
    assert suggested(env, TUE) == []


# ---------- The fake Google ----------


class Google:
    """Enough of Google to be wrong about: it refuses what the documentation says the real one refuses."""

    def __init__(self):
        self.calls, self.events, self.changes = [], {}, []
        self.scope, self.refresh_token = google_calendar.READ_SCOPE, REFRESH
        self.answers = {}  # path -> response instead of the usual one
        self.hooks = {}  # path -> what happens, once, while the app waits for that answer
        self.page_size, self.version, self.expired = 100, 0, False
        self.gives_sync_token = True

    def put(self, event_id, day=TUE, start="14:00", end="15:00", *, title=TITLE, answer="accepted", uid=None, raw=None, **extra):
        self.version += 1
        self.events[event_id] = {
            "id": event_id, "iCalUID": uid or f"{event_id}@google.com", "status": "confirmed", "summary": title,
            "start": {"dateTime": at(day, start).isoformat()}, "end": {"dateTime": at(day, end).isoformat()},
            "organizer": {}, "attendees": [{"self": True, "responseStatus": answer}], **extra, **(raw or {})}
        self.changes.append((self.version, event_id))

    def delete(self, event_id, **left):
        self.version += 1
        self.events[event_id] = {"id": event_id, "status": "cancelled", **left}
        self.changes.append((self.version, event_id))

    def paths(self):
        return [c.url.path.rsplit("/", 1)[-1] for c in self.calls]

    def handle(self, request):
        self.calls.append(request)
        assert request.url.scheme == "https"
        path = request.url.path.rsplit("/", 1)[-1]
        self.hooks.pop(path, lambda: None)()
        if path in self.answers:
            answer = self.answers[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if (request.url.host, path) == ("oauth2.googleapis.com", "revoke"):
            return httpx.Response(200, json={})
        if (request.url.host, path) == ("oauth2.googleapis.com", "token"):
            form = parse_qs(request.content.decode())
            body = {"access_token": ACCESS, "expires_in": 3599, "scope": self.scope, "token_type": "Bearer"}
            if form["grant_type"] == ["authorization_code"] and self.refresh_token:
                body["refresh_token"] = self.refresh_token
            return httpx.Response(200, json=body)
        assert (request.url.host, request.url.path) == ("www.googleapis.com", "/calendar/v3/calendars/primary/events")
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        q = dict(request.url.params)
        assert q["singleEvents"] == "true" and q["maxAttendees"] == "1"
        if "syncToken" in q:
            if "timeMin" in q or "timeMax" in q:
                return httpx.Response(400, json={"error": {"message": PROVIDER_TEXT}})
            if self.expired:
                self.expired = False
                return httpx.Response(410, json={"error": {"errors": [{"reason": "fullSyncRequired"}], "message": PROVIDER_TEXT}})
            since = int(q["syncToken"].removeprefix("sync-token-"))
            found = [self.events[i] for i in dict.fromkeys(i for v, i in self.changes if v > since)]
        else:
            low, high = (datetime.fromisoformat(q[k]) for k in ("timeMin", "timeMax"))
            assert low.tzinfo and high.tzinfo
            found = [e for e in self.events.values() if e["status"] != "cancelled" and (
                "dateTime" not in e["start"] or (datetime.fromisoformat(e["end"]["dateTime"]) > low
                                                 and datetime.fromisoformat(e["start"]["dateTime"]) < high))]
        skip = int(q.get("pageToken", 0))
        body = {"items": found[skip:skip + self.page_size]}
        if skip + self.page_size < len(found):
            body["nextPageToken"] = str(skip + self.page_size)
        elif self.gives_sync_token:
            body["nextSyncToken"] = f"sync-token-{self.version}"
        return httpx.Response(200, json=body)


@pytest.fixture()
def google(env, monkeypatch):
    fake, real_client = Google(), httpx.Client
    monkeypatch.setattr(get_settings(), "google_oauth_client_id", "test-google-client-id")
    monkeypatch.setattr(get_settings(), "google_oauth_client_secret", "test-google-client-secret")
    monkeypatch.setattr(get_settings(), "app_base_url", APP)
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(fake.handle), **kw))
    monkeypatch.setattr(service, "business_today", lambda: WEEK + timedelta(days=6))
    return fake


def connect(env, who=MAYA):
    resp = _callback(env.client, "google", code=CODE, state=_start(env.client, env.h(who), "google"))
    return resp.headers["location"]


@pytest.fixture()
def live(env, google):
    """Maya's calendar is connected; the calls so far are forgotten."""
    assert connect(env) == f"{APP}/?connected=google"
    google.calls.clear()
    return google


def sync(env, status=200, who=MAYA):
    resp = env.client.post(SYNC, headers=env.h(who))
    assert resp.status_code == status, resp.text
    return {k: v for k, v in resp.json().items() if v}


def live_state(env, who=MAYA):
    return sources(env, who)["calendar"]["live_calendar"]


def make_due(env):
    env.db.query(SyncState).filter_by(source="google_calendar").update(
        {"last_attempt_at": datetime.now(timezone.utc) - timedelta(minutes=16)})
    env.db.commit()


def connections(env):
    env.db.expire_all()
    return env.db.query(CalendarConnection).all()


def privacy(env, on=False):
    assert env.client.put("/api/auth/me/privacy", headers=env.h(MAYA), json={"calendar_enabled": on}).status_code == 200


def disconnect(env):
    resp = env.client.delete(CONNECTION, headers=env.h(MAYA))
    assert resp.status_code == 200, resp.text
    return resp


# ---------- Connecting ----------


def test_us34_off_without_credentials(env):
    state = live_state(env)
    assert (state["available"], state["connected"], state["recovery_action"]) == (False, False, None)
    assert env.client.post("/api/integrations/google/connect", headers=env.h(MAYA)).status_code == 503
    assert env.client.post(SYNC, headers=env.h(MAYA)).status_code == 503


def test_us34_every_address_needs_a_login(env, google):
    for method, url in (("POST", "/api/integrations/google/connect"), ("POST", SYNC), ("DELETE", CONNECTION)):
        assert env.client.request(method, url).status_code == 401
    assert google.calls == []


def test_us34_asks_for_the_smallest_scope_and_stores_the_token_encrypted(env, google):
    resp = env.client.post("/api/integrations/google/connect", headers=env.h(MAYA))
    url = urlsplit(resp.json()["authorize_url"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (url.scheme, url.netloc, url.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert query.pop("state") and query == {
        "client_id": "test-google-client-id", "redirect_uri": f"{APP}/api/integrations/google/connect/callback",
        "scope": "https://www.googleapis.com/auth/calendar.events.owned.readonly", "response_type": "code",
        "access_type": "offline", "prompt": "consent"}
    assert connect(env) == f"{APP}/?connected=google"
    row, = connections(env)
    assert row.user_id == env.uid(MAYA) and REFRESH not in row.refresh_token_encrypted
    assert decrypt_secret(row.refresh_token_encrypted) == REFRESH
    assert ACCESS not in str(vars(row))
    state = live_state(env)
    assert (state["available"], state["connected"], state["last_sync_at"]) == (True, True, None)


@pytest.mark.parametrize("change,code", [
    ({"scope": "openid"}, "scope"),
    ({"refresh_token": None}, "exchange"),
    ({"answers": {"token": httpx.Response(400, json={"error": "invalid_grant", "error_description": PROVIDER_TEXT})}}, "exchange"),
    ({"answers": {"token": httpx.ConnectError(PROVIDER_TEXT)}}, "exchange"),
])
def test_us34_a_connection_that_is_not_complete_is_refused(env, google, change, code):
    vars(google).update(change)
    assert connect(env) == f"{APP}/?connect_error={code}"
    assert connections(env) == []


def test_us34_state_of_another_browser_or_tool_never_reaches_google(env, google):
    _start(env.client, env.h(MAYA), "google")
    assert _callback(env.client, "google", code=CODE, state="guess").headers["location"] == f"{APP}/?connect_error=state"
    assert google.calls == [] and connections(env) == []


@pytest.mark.parametrize("event,code", [("switch", "collection_off"), ("logout", "state"), ("leaves", "user_inactive")])
def test_us34_what_happens_while_google_answers_can_stop_the_connect(env, google, event, code):
    headers, uid = env.h(MAYA), env.uid(MAYA)
    actions = {
        "switch": lambda: privacy(env),
        "logout": lambda: env.client.post("/api/auth/logout", headers=headers),
        "leaves": lambda: (env.db.query(User).filter_by(id=uid).update({"is_active": False}), env.db.commit()),
    }
    google.hooks["token"] = actions[event]
    assert connect(env) == f"{APP}/?connect_error={code}" and connections(env) == []


def test_us34_connecting_needs_the_switch(env, google):
    privacy(env)
    assert env.client.post("/api/integrations/google/connect", headers=env.h(MAYA)).status_code == 409
    assert google.calls == []


# ---------- Reading ----------


def test_us34_first_sync_follows_the_same_rules_as_a_file(env, live):
    live.page_size = 3
    live.put("yes")
    live.put("no", answer="declined")
    live.put("maybe", MON, title="Sync", answer="tentative")
    live.put("open", MON, title="Sync", answer="needsAction")
    live.put("mine", WED, attendees=[{"responseStatus": "accepted"}], organizer={"self": True})
    live.put("alone", WED, title="Dentist", attendees=[], organizer={"self": True})
    live.put("day", raw={"start": {"date": TUE.isoformat()}, "end": {"date": WED.isoformat()}})
    live.put("endless", endTimeUnspecified=True)
    live.put("too-old", BEFORE - timedelta(days=60))
    assert sync(env) == {"imported": 4, "skipped_declined": 1, "skipped_not_invited": 1, "skipped_all_day": 1,
                         "skipped_no_end": 1}
    rows = {r.external_event_id.split(":")[2].split("@")[0]: r for r in meetings(env)}
    assert {k: (r.response, r.match_status) for k, r in rows.items()} == {
        "yes": ("accepted", "matched"), "maybe": ("tentative", "needs_project"),
        "open": ("needs-action", "needs_project"), "mine": ("accepted", "matched")}
    assert "Dentist" not in str([vars(r) for r in meetings(env)])
    first = next(c for c in live.calls if c.url.path.endswith("events"))
    period = live_state(env)
    assert (period["period_start"], period["period_end"]) == (
        (WEEK - timedelta(weeks=4)).isoformat(), (WEEK + timedelta(days=6)).isoformat())
    assert datetime.fromisoformat(first.url.params["timeMin"]) == at(WEEK - timedelta(weeks=4), "00:00")
    assert datetime.fromisoformat(first.url.params["timeMax"]) == at(WEEK + timedelta(days=7), "00:00")
    assert suggested(env, TUE) == [1]


def test_us34_later_syncs_read_only_changes(env, live):
    live.put("m")
    live.put("far", TUE + timedelta(days=200))
    sync(env)
    live.calls.clear()
    assert sync(env) == {}
    live.put("m", THU, "10:00", "12:00")
    live.put("next-year", TUE + timedelta(days=300))
    assert sync(env) == {"updated": 1, "skipped_outside_period": 1}
    assert all("syncToken" in c.url.params for c in live.calls if c.url.path.endswith("events"))
    assert [when(r) for r in meetings(env)] == [slot(THU, "10:00", "12:00")]
    # A known meeting is followed even out of the period, so it is not suggested at its old time.
    live.put("m", TUE + timedelta(days=100))
    assert sync(env) == {"updated": 1}
    assert suggested(env, THU) == []


def test_us34_a_deleted_meeting_may_come_with_nothing_but_its_id(env, live):
    live.put("m")
    live.put("s_1", MON, uid="s", recurringEventId="s", originalStartTime={"dateTime": at(MON, "14:00").isoformat()})
    live.put("s_2", WED, uid="s", recurringEventId="s", originalStartTime={"dateTime": at(WED, "14:00").isoformat()})
    assert sync(env) == {"imported": 3}
    confirm(env, TUE)
    before = lines(env)
    live.delete("m")
    live.delete("s_1", recurringEventId="s", originalStartTime={"dateTime": at(MON, "14:00").isoformat()})
    live.delete("never-seen")
    assert sync(env) == {"updated": 2, "skipped_cancelled": 1}
    assert [r.response for r in meetings(env)] == ["cancelled", "cancelled", "accepted"]
    assert (suggested(env, MON), suggested(env, TUE), suggested(env, WED)) == ([], [1], [1])
    assert {ln for ln in before if ln[3] == "confirmed"} <= set(lines(env))  # the confirmed line did not change
    live.delete("s")  # the whole series
    assert sync(env)["updated"] == 1 and suggested(env, WED) == []


def test_us34_a_moved_occurrence_keeps_its_identity_and_the_confirmed_line(env, live):
    original = {"uid": "s", "recurringEventId": "s", "originalStartTime": {"dateTime": at(OLD_TUE, "14:00").isoformat()}}
    live.put("s_1", OLD_TUE, **original)
    sync(env)
    confirm(env, OLD_TUE, BEFORE)
    before = lines(env)
    live.put("s_1", TUE, "09:00", "10:00", **original)
    assert sync(env) == {"updated": 1}
    row, = meetings(env)
    assert when(row) == slot(TUE, "09:00", "10:00")
    assert suggested(env, TUE) == [] and lines(env) == before


def test_us34_a_meeting_known_from_a_file_is_not_added_twice(env, live):
    imported(env, vevent("m@google.com"), vevent("s@google.com", MON, extra=["RRULE:FREQ=DAILY;COUNT=2"]))
    old = old_row(env, "old@google.com", WED)
    live.put("m")
    live.put("old", THU)
    live.put("s_1", MON, uid="s@google.com", recurringEventId="s",
             originalStartTime={"dateTime": at(MON, "14:00").astimezone(timezone(timedelta(hours=9))).isoformat()})
    assert sync(env) == {"unchanged": 2, "updated": 1}
    assert len(meetings(env)) == 3 and when(env.db.get(ActivityLog, old)) == slot(THU)


def test_us34_a_file_does_not_change_a_meeting_of_the_live_calendar(env, live):
    live.put("m", THU)
    sync(env)
    for stale in (vevent("m@google.com", TUE), vevent("m@google.com", THU, answer="DECLINED"),
                  vevent("m@google.com", THU, extra=["STATUS:CANCELLED"])):
        assert imported(env, stale) == {"unchanged": 1}
    assert imported(env, vevent("only-in-file", MON)) == {"imported": 1}
    assert [(when(r), r.response) for r in meetings(env)] == [(slot(MON), "accepted"), (slot(THU), "accepted")]
    disconnect(env)
    assert imported(env, vevent("m@google.com", TUE)) == {"updated": 1}  # now the file is all there is


def test_us34_a_file_helps_out_while_the_access_has_ended(env, live):
    live.put("m")
    sync(env)
    live.answers["token"] = httpx.Response(400, json={"error": "invalid_grant"})
    sync(env, 409)
    assert imported(env, vevent("m@google.com", THU)) == {"updated": 1}
    live.answers.clear()
    live.put("m", WED)
    connect(env)
    assert sync(env) == {"updated": 1}
    assert [when(r) for r in meetings(env)] == [slot(WED)]


@pytest.mark.parametrize("ended", [True, False])
def test_us34_connecting_again_withdraws_what_was_deleted_meanwhile(env, live, ended):
    live.put("deleted", MON)
    live.put("confirmed", TUE)
    live.put("stays", WED)
    sync(env)
    confirm(env, TUE)
    line = next(ln for ln in lines(env) if ln[3] == "confirmed")
    if ended:
        live.answers["token"] = httpx.Response(400, json={"error": "invalid_grant"})
        sync(env, 409)
        live.answers.clear()
    live.delete("deleted")
    live.delete("confirmed")
    connect(env)
    assert (suggested(env, MON), suggested(env, TUE), suggested(env, WED)) == ([], [1], [1])
    assert [r.response for r in meetings(env)] == ["cancelled", "cancelled", "accepted"]
    assert line in lines(env) and live_state(env)["last_error_code"] is None


def test_us34_another_google_account_replaces_the_meetings_of_the_first(env, live):
    live.put("old", MON)
    live.put("old-confirmed", TUE)
    live.put("both", THU)
    sync(env)
    confirm(env, TUE)
    line = next(ln for ln in lines(env) if ln[3] == "confirmed")
    both = live.events["both"]
    live.events.clear()
    live.events["both"] = both
    live.put("new", WED)
    connect(env)
    assert sync(env) == {"imported": 1, "unchanged": 1, "updated": 2}
    assert [suggested(env, d) for d in (MON, TUE, WED, THU)] == [[], [1], [1], [1]]
    assert line in lines(env)


def test_us34_a_listing_without_a_sync_token_is_kept_and_read_again(env, live):
    live.gives_sync_token, live.page_size = False, 1
    live.put("m")
    live.put("n", MON)
    assert sync(env) == {"imported": 2}
    assert connections(env)[0].sync_token is None and live_state(env)["last_error_code"] is None
    live.delete("n")
    live.calls.clear()
    assert sync(env) == {"unchanged": 1, "updated": 1}
    assert "timeMin" in live.calls[1].url.params
    live.gives_sync_token = True
    sync(env)
    assert connections(env)[0].sync_token


def test_us34_withdrawn_sync_token_starts_again_without_duplicates(env, live):
    for event_id, day in (("m", TUE), ("gone", WED), ("moved", MON)):
        live.put(event_id, day)
    sync(env)
    ids = {r.id for r in meetings(env)}
    live.delete("gone")
    live.put("moved", THU)
    live.expired = True
    live.calls.clear()
    assert sync(env) == {"unchanged": 1, "updated": 2}
    assert live.paths() == ["token", "events", "events"]
    assert "syncToken" in live.calls[1].url.params and "timeMin" in live.calls[2].url.params
    assert {r.id for r in meetings(env)} == ids
    assert sorted((r.response, when(r)[0]) for r in meetings(env)) == [
        ("accepted", at(TUE, "14:00")), ("accepted", at(THU, "14:00")), ("cancelled", at(WED, "14:00"))]
    assert live_state(env)["last_error_code"] is None


def test_us34_a_new_week_reads_the_whole_new_period(env, live, monkeypatch):
    live.put("later", TUE + timedelta(days=7))
    assert sync(env) == {}
    monkeypatch.setattr(service, "business_today", lambda: WEEK + timedelta(days=7))
    live.calls.clear()
    assert sync(env) == {"imported": 1}
    assert "timeMin" in live.calls[1].url.params


def test_us34_a_single_meeting_that_starts_to_repeat_stays_one_row(env, live):
    live.put("x", uid="x")
    sync(env)
    del live.events["x"]
    live.put("x_1", uid="x", recurringEventId="x", originalStartTime={"dateTime": at(TUE, "14:00").isoformat()})
    live.expired = True
    sync(env)
    row, = meetings(env)
    assert row.response == "accepted" and suggested(env, TUE) == [1]


def test_us34_untrusted_entries_never_break_a_sync(env, live):
    sync(env)
    live.put("ok")
    for n, bad in enumerate(({}, {"start": None}, {"start": "x"}, {"iCalUID": 5}, {"iCalUID": " "}, {"attendees": "x"},
                             {"end": {"dateTime": at(MON, "09:00").isoformat()}}, {"start": {"date": 7}},
                             {"originalStartTime": {"dateTime": "0001-01-01T00:00:00+14:00"}},
                             {"end": {"dateTime": "9999-12-31T23:59:00-12:00"}})):
        live.put(f"bad-{n}", raw=bad) if bad else live.put("nul", MON, title="NOVA\x00 call")
    live.put("z" * 1025)
    assert from_google({}) is None
    counts = sync(env)
    assert counts["imported"] == 2 and counts["skipped_invalid"] == 10
    assert [r.detail for r in meetings(env)] == ["NOVA call", TITLE]


# ---------- Failures ----------

FAILURES = [
    ("token", httpx.Response(400, json={"error": "invalid_grant", "error_description": PROVIDER_TEXT}),
     409, "google_access_ended", "reconnect_calendar"),
    ("events", httpx.Response(401, json={"error": {"errors": [{"reason": "authError"}], "message": PROVIDER_TEXT}}),
     409, "google_access_ended", "reconnect_calendar"),
    ("events", httpx.Response(403, json={"error": {"errors": [{"reason": "insufficientPermissions"}], "message": PROVIDER_TEXT}}),
     409, "google_permission", "reconnect_calendar"),
    ("events", httpx.Response(403, json={"error": {"errors": [{"reason": "userRateLimitExceeded"}], "message": PROVIDER_TEXT}}),
     503, "google_rate_limited", "try_again_later"),
    ("events", httpx.Response(429, text=PROVIDER_TEXT), 503, "google_rate_limited", "try_again_later"),
    ("events", httpx.Response(500, text=PROVIDER_TEXT), 503, "google_unavailable", "try_again_later"),
    ("token", httpx.Response(503, text=PROVIDER_TEXT), 503, "google_unavailable", "try_again_later"),
    ("events", httpx.ReadTimeout(PROVIDER_TEXT), 503, "google_unavailable", "try_again_later"),
    ("events", httpx.Response(302, headers={"location": "http://169.254.169.254/"}), 503, "google_unavailable", "try_again_later"),
    ("events", httpx.Response(200, text="not json"), 503, "google_unavailable", "try_again_later"),
    ("events", httpx.Response(200, json={}), 503, "google_unavailable", "try_again_later"),
    ("events", httpx.Response(403, json={"error": {"errors": [{"reason": "accessNotConfigured"}], "message": PROVIDER_TEXT}}),
     503, "google_setup", "ask_it"),
    ("token", httpx.Response(401, json={"error": "invalid_client", "error_description": PROVIDER_TEXT}), 503, "google_setup", "ask_it"),
]


@pytest.mark.parametrize("path,answer,status,code,action", FAILURES)
def test_us34_failures_have_our_own_code_and_the_retry_works(env, live, caplog, path, answer, status, code, action):
    caplog.set_level(logging.DEBUG)
    live.put("m")
    sync(env)
    confirm(env, TUE)
    evidence, before, good = [vars(r).copy() for r in meetings(env)], lines(env), live_state(env)["last_sync_at"]
    live.put("m", THU)
    live.answers[path] = answer
    failed = env.client.post(SYNC, headers=env.h(MAYA))
    assert failed.status_code == status
    state = live_state(env)
    assert (state["last_error_code"], state["recovery_action"], state["last_sync_at"]) == (code, action, good)
    assert state["last_attempt_at"] > good and state["connected"] is True
    assert [when(r) for r in meetings(env)] == [slot(TUE)] and len(evidence) == 1 and lines(env) == before
    env.db.expire_all()
    seen = failed.text + str(sources(env)) + caplog.text + str([vars(s) for s in env.db.query(SyncState)])
    assert PROVIDER_TEXT not in seen and "169.254" not in str([c.url for c in live.calls])
    assert not [s for s in SECRETS if s in seen]

    del live.answers[path]
    assert sync(env) == {"updated": 1}
    state = live_state(env)
    assert (state["last_error_code"], state["recovery_action"]) == (None, None) and len(meetings(env)) == 1


def test_us34_a_listing_cut_off_half_way_changes_nothing(env, live):
    for n in range(4):
        live.put(f"m{n}", MON, f"{10 + n}:00", f"{10 + n}:30")
    live.page_size = 2
    live.hooks["events"] = lambda: live.hooks.update(events=lambda: live.answers.update(events=httpx.Response(500)))
    sync(env, 503)
    assert meetings(env) == [] and connections(env)[0].sync_token is None
    live.answers.clear()
    assert sync(env) == {"imported": 4}


def test_us34_a_database_failure_keeps_the_old_sync_token(env, live, monkeypatch, caplog):
    live.put("m")
    sync(env)
    token = connections(env)[0].sync_token
    live.put("m", THU, title=PROVIDER_TEXT)
    live.put("n", MON)
    with monkeypatch.context() as broken:
        broken.setattr(service.integrations_repo, "add_activity", lambda db, row: 1 / 0)
        sync(env, 503)
    assert [when(r) for r in meetings(env)] == [slot(TUE)] and connections(env)[0].sync_token == token
    assert live_state(env)["last_error_code"] == "unexpected" and PROVIDER_TEXT not in caplog.text
    assert sync(env) == {"updated": 1, "imported": 1}


def test_us34_a_changed_encryption_key_asks_to_reconnect(env, live, monkeypatch):
    monkeypatch.setattr(get_settings(), "token_encryption_key", "another-test-only-key")
    sync(env, 409)
    assert live_state(env)["last_error_code"] == "google_access_ended" and live.calls == []


# ---------- My timesheet ----------


def test_us34_my_timesheet_syncs_at_most_every_15_minutes(env, live):
    live.put("m")
    assert suggested(env, TUE) == [1]
    live.put("m", THU)
    live.calls.clear()
    assert suggested(env, TUE) == [1] and live.calls == []
    make_due(env)
    assert (suggested(env, TUE), suggested(env, THU)) == ([], [1])
    assert live.paths() == ["token", "events"]


@pytest.mark.parametrize("path,answer", [f[:2] for f in FAILURES] + [("token", RuntimeError(PROVIDER_TEXT))])
def test_us34_my_timesheet_opens_whatever_google_does(env, live, path, answer):
    live.answers[path] = answer
    sheet = open_week(env.client, env.h(MAYA))
    assert add_line(env.client, env.h(MAYA), sheet, MON, 2).status_code == 201
    asked = len(live.calls)
    open_week(env.client, env.h(MAYA))
    assert asked and len(live.calls) == asked  # a failure waits 15 minutes too


def test_us34_a_connection_that_ended_is_not_tried_again_by_itself(env, live):
    live.answers["token"] = httpx.Response(400, json={"error": "invalid_grant"})
    open_week(env.client, env.h(MAYA))
    make_due(env)
    live.calls.clear()
    open_week(env.client, env.h(MAYA))
    assert live.calls == []
    live.answers.clear()
    live.put("m")
    assert connect(env) == f"{APP}/?connected=google"
    assert live_state(env)["last_error_code"] is None
    assert suggested(env, TUE) == [1]  # at once, not after 15 minutes


def test_us34_google_gets_five_seconds_and_no_more(env, live):
    live.put("m")
    live.hooks["events"] = lambda: time.sleep(7)
    headers = env.h(MAYA)
    started = time.monotonic()
    resp = env.client.get("/api/timesheets/me", params={"week_start": WEEK.isoformat()}, headers=headers)
    assert resp.status_code == 200 and 4.9 < time.monotonic() - started < 6.5


def test_us34_a_slow_google_is_given_up_in_time(env, live, monkeypatch):
    monkeypatch.setattr(google_calendar, "LIMIT_SECONDS", 0.3)
    live.put("m")
    live.hooks["events"] = lambda: time.sleep(1.5)
    started = time.monotonic()
    assert suggested(env, TUE) == []
    assert time.monotonic() - started < 1.2
    assert live_state(env)["last_error_code"] == "google_unavailable"


def test_us34_the_limit_covers_all_pages_together(env, live, monkeypatch):
    monkeypatch.setattr(google_calendar, "LIMIT_SECONDS", 0.3)
    live.page_size = 1
    for n in range(20):
        live.put(f"m{n}")

    def slow():
        time.sleep(0.1)
        live.hooks["events"] = slow

    live.hooks["events"] = slow
    sync(env, 503)
    time.sleep(0.3)
    assert len(live.calls) < 8  # the abandoned call stops too


def test_us34_nothing_is_open_in_the_database_while_google_answers(env, live):
    env.db.commit()
    seen = []

    def look():
        seen.append([s for s in _sessions.values() if s.in_transaction()])

    live.hooks.update(token=look, events=look)
    assert env.client.get("/api/timesheets/me", params={"week_start": WEEK.isoformat()}, headers=env.h(MAYA)).status_code == 200
    assert seen == [[], []]
    env.h(DANIEL)
    env.db.commit()
    live.hooks["token"] = look
    connect(env, DANIEL)
    assert len(seen) == 3 and seen[2] == []


# ---------- Two at once ----------


def test_us34_two_syncs_at_once_store_everything_once(env, live):
    live.put("m")
    headers = env.h(MAYA)

    def second():
        live.put("n", MON)
        assert env.client.post(SYNC, headers=headers).json()["imported"] == 2

    live.hooks["events"] = second
    assert sync(env) == {}  # the faster one stored it all; this result is dropped
    assert len(meetings(env)) == 2 and live_state(env)["last_error_code"] is None
    assert sync(env) == {}


@needs_postgres
def test_us34_two_syncs_that_finish_at_the_same_moment(env, live, monkeypatch):
    for n in range(5):
        live.put(f"m{n}", MON, f"{10 + n}:00", f"{10 + n}:30")
    headers, list_events, both = env.h(MAYA), google_calendar.list_events, Barrier(2)

    def together(*args):
        listing = list_events(*args)
        both.wait(10)
        return listing

    monkeypatch.setattr(google_calendar, "list_events", together)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda c: c.post(SYNC, headers=headers), [env.client, TestClient(env.client.app)], timeout=30))
    assert [a.status_code for a in answers] == [200, 200]
    assert sorted(a.json()["imported"] for a in answers) == [0, 5] and len(meetings(env)) == 5


@pytest.mark.parametrize("event", ["disconnect", "switch", "reconnect", "leaves"])
def test_us34_a_result_that_comes_too_late_is_dropped(env, live, event):
    live.put("m")
    uid = env.uid(MAYA)
    env.h(MAYA)
    live.hooks["events"] = {
        "disconnect": lambda: disconnect(env), "switch": lambda: privacy(env), "reconnect": lambda: connect(env),
        "leaves": lambda: (env.db.query(User).filter_by(id=uid).update({"is_active": False}), env.db.commit()),
    }[event]
    resp = env.client.post(SYNC, headers=env.h(MAYA))
    assert resp.status_code == 409 and "nothing was saved" in resp.json()["detail"]  # not "synced"
    assert meetings(env) == [] and env.db.query(CalendarEventLink).count() == 0
    assert len(connections(env)) == (event != "disconnect")
    assert all(c.sync_token is None for c in connections(env))


def test_us34_my_timesheet_stays_silent_when_the_result_is_dropped(env, live):
    live.put("m")
    env.h(MAYA)
    live.hooks["events"] = lambda: privacy(env)
    open_week(env.client, env.h(MAYA))
    assert "events" in live.paths() and meetings(env) == []


# ---------- Switch, disconnecting, leaving ----------


def test_us34_switched_off_means_no_request_and_no_collection(env, live):
    live.put("m")
    privacy(env)
    sync(env, 409)
    open_week(env.client, env.h(MAYA))
    assert live.calls == [] and meetings(env) == []
    state = live_state(env)
    assert (state["connected"], state["recovery_action"]) == (True, "turn_on_collection")
    privacy(env, True)
    assert sync(env) == {"imported": 1}


@pytest.mark.parametrize("revoked", [httpx.Response(200, json={}), httpx.Response(400, json={"error": PROVIDER_TEXT}),
                                     httpx.ConnectError(PROVIDER_TEXT)])
def test_us34_disconnecting_deletes_the_token_whatever_google_says(env, live, caplog, revoked):
    live.put("m")
    sync(env)
    confirm(env, TUE)
    before = lines(env)
    live.answers["revoke"] = revoked
    live.hooks["revoke"] = lambda: pytest.fail("still stored") if connections(env) else env.db.commit()
    live.calls.clear()
    out = disconnect(env)
    assert next(s for s in out.json() if s["source"] == "calendar")["live_calendar"]["connected"] is False
    assert live.paths() == ["revoke"]
    assert live.calls[0].content.decode() == "token=1%2F%2Ftest-refresh-token" and not live.calls[0].url.query
    assert connections(env) == [] and env.db.query(CalendarEventLink).count() == 0
    assert env.db.query(SyncState).filter_by(source="google_calendar").count() == 0
    assert len(meetings(env)) == 1 and lines(env) == before  # what was collected stays
    assert PROVIDER_TEXT not in out.text + caplog.text and REFRESH not in caplog.text
    sync(env, 409)
    disconnect(env)  # again: nothing happens
    assert live.paths() == ["revoke"]


def test_us34_someone_who_comes_back_must_connect_again(env, live):
    live.put("m")
    sync(env)
    event_bus.unsubscribe("identity.user_deactivated", service._on_user_deactivated)
    try:
        _deactivate(env, MAYA)
    finally:
        event_bus.subscribe("identity.user_deactivated", service._on_user_deactivated)
    assert len(connections(env)) == 1  # the event was lost
    back = env.client.post("/api/account-requests/lifecycle", headers=env.h(NADIA), json={
        "target_user_id": env.uid(MAYA), "request_type": "reactivation", "reason": "Came back"})
    assert back.status_code in (200, 201), back.text
    assert len(connections(env)) == 1  # asking for it changes nothing yet
    live.calls.clear()
    back = env.client.post(f"/api/account-requests/{back.json()['id']}/review", headers=env.h("it.manager@surge.global"),
                           json={"decision": "approve", "review_note": "Verified"})
    assert back.status_code == 200, back.text
    assert connections(env) == [] and env.db.query(CalendarEventLink).count() == 0 and live.calls == []
    assert env.db.get(User, env.uid(MAYA)).is_active and len(meetings(env)) == 1


def test_us34_deactivating_deletes_the_token(env, live):
    _deactivate(env, MAYA)
    assert connections(env) == [] and live.paths() == ["revoke"]


def test_us34_a_revoke_that_fails_does_not_stop_a_deactivation(env, live):
    live.answers["revoke"] = httpx.ConnectError(PROVIDER_TEXT)
    _deactivate(env, MAYA)
    assert connections(env) == []


# ---------- Who sees what ----------


def test_us34_only_the_person_sees_or_changes_their_connection(env, live):
    for other in (DANIEL, SARAH, NADIA, ALEX, ELENA):
        assert live_state(env, other)["connected"] is False
        sync(env, 409, other)
        assert env.client.delete(CONNECTION, headers=env.h(other)).status_code == 200
    assert len(connections(env)) == 1 and live.calls == []


def test_us34_no_secret_in_answers_logs_or_audit(env, google, caplog):
    caplog.set_level(logging.DEBUG)
    google.put("m")
    connect(env)
    sync(env)
    sync(env)
    answers = json.dumps(sources(env)) + env.client.get("/api/security/audit-logs", headers=env.h(ELENA)).text
    disconnect(env)
    env.db.expire_all()
    audit = env.db.query(SecurityAuditLog).filter(SecurityAuditLog.event_type.like("calendar.%")).all()
    assert [(a.event_type, a.actor_user_id, a.target_user_id) for a in audit] == [
        (e, env.uid(MAYA), env.uid(MAYA)) for e in ("calendar.connected", "calendar.disconnected")]
    everything = answers + caplog.text + str([(a.detail, a.metadata_json) for a in audit])
    assert not [s for s in SECRETS if s in everything]
    manager = env.client.get("/api/integrations/evidence-presence", headers=env.h(ALEX),
                             params={"user_id": env.uid(MAYA), "week_start": WEEK.isoformat()})
    assert manager.status_code == 200 and TITLE not in manager.text


def test_us34_the_timesheet_contract_never_raises(env, live, monkeypatch, caplog):
    monkeypatch.setattr(service.integrations_repo, "get_calendar_connection", lambda *a, **k: 1 / 0)
    integrations_contract.sync_live_calendar_if_due(env.db, user_id=env.uid(MAYA))
    assert "live calendar sync failed: ZeroDivisionError" in caplog.text
    assert date.fromisoformat(open_week(env.client, env.h(MAYA))["week_start"]) == WEEK
