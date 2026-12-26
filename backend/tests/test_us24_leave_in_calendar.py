"""US24 approved leave in the person's Google Calendar, against the fake Google of US34 taught to write."""

import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy.orm.session import _sessions
from test_connect_accounts import APP, _callback
from test_timesheets import TUE, open_week
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    DANIEL, ELENA, MAYA, NADIA, SARAH, SECRET, _deactivate, env,
)
from test_us34_live_calendar import (  # noqa: F401 (google: fixture)
    ACCESS, CODE, PROVIDER_TEXT, SECRETS, SYNC, Google, connect, connections, disconnect, google, imported,
    live_state, make_due, meetings, privacy, sources, sync, vevent,
)

from app.core.config import get_settings
from app.modules.identity.models import SecurityAuditLog
from app.modules.integrations import google_calendar, service
from app.modules.integrations.leave_events import is_leave_event
from app.modules.integrations.models import CalendarLeaveEvent, CalendarLeaveSwitch, SyncState
from app.modules.leave.models import LeaveHoliday, LeaveRequest

THU, FRI, MON, TUE2, WED = (date(2027, 1, d) for d in (7, 8, 11, 12, 13))
WRITE = "https://www.googleapis.com/auth/calendar.events.owned"
READ = WRITE + ".readonly"
OFF = "/api/integrations/google/leave-events"
_RealClient = httpx.Client


def merged(old, patch):
    """Google's patch rules: null removes a field, an object is merged, anything else replaces."""
    new = {**(old or {})}
    for key, value in patch.items():
        if value is None:
            new.pop(key, None)
        else:
            new[key] = merged(new.get(key), value) if isinstance(value, dict) else value
    return new


class WritingGoogle(Google):
    """Refuses what the documentation says: a used id (409), a missing one (404), a deleted one again (410)."""

    keeps_deleted_ids = filters = True

    def handle(self, request):
        path = request.url.path.removeprefix("/calendar/v3/calendars/primary/events")
        own = "privateExtendedProperty" in request.url.params
        if request.url.host != "www.googleapis.com" or (request.method == "GET" and not own):
            return super().handle(request)
        self.calls.append(request)
        assert request.headers["authorization"] == f"Bearer {ACCESS}"
        kind = "own" if own else {"POST": "insert", "PATCH": "update", "DELETE": "delete"}[request.method]
        self.hooks.pop(kind, lambda: None)()
        answer = self.answers.get(kind)
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer
        if own:
            assert "syncToken" not in request.url.params
            key, value = request.url.params["privateExtendedProperty"].split("=")
            return httpx.Response(200, json={"kind": "calendar#events", "items": [
                e for e in self.events.values() if e["status"] != "cancelled"
                and not self.filters or e.get("extendedProperties", {}).get("private", {}).get(key) == value]})
        assert request.url.params["sendUpdates"] == "none"
        body = json.loads(request.content) if request.content else {}
        event_id = path.strip("/") or body["id"]
        old = self.events.get(event_id)
        if kind == "insert":
            assert re.fullmatch("[0-9a-v]{5,1024}", event_id)
            if old and (old["status"] != "cancelled" or self.keeps_deleted_ids):
                return httpx.Response(409, json={"error": {"errors": [{"reason": "duplicate"}], "message": PROVIDER_TEXT}})
        elif old is None:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        elif kind == "delete":
            if old["status"] == "cancelled":
                return httpx.Response(410, json={"error": {"errors": [{"reason": "deleted"}]}})
            self.delete(event_id)
            return httpx.Response(204)
        if kind == "update":
            assert set(body) == {"status", "summary", "start", "end", "visibility", "transparency", "recurrence",
                                 "extendedProperties"}
            body = merged(old, body)
        self.version += 1
        self.events[event_id] = {**body, "id": event_id, "iCalUID": f"{event_id}@google.com", "organizer": {"self": True}}
        self.changes.append((self.version, event_id))
        return httpx.Response(200, json=self.events[event_id])

    def writes(self):
        return [c.method for c in self.calls if c.url.host == "www.googleapis.com" and c.method != "GET"]


@pytest.fixture()
def writing(env, google, monkeypatch):
    """Maya reads her calendar and has switched leave on; the calls so far are forgotten."""
    fake = WritingGoogle()
    monkeypatch.setattr(httpx, "Client", lambda **kw: _RealClient(transport=httpx.MockTransport(fake.handle), **kw))
    assert connect(env) == f"{APP}/?connected=google"
    assert switch_on(env, fake) == f"{APP}/?connected=google"
    fake.calls.clear()
    return fake


def ask(env, leave_events=True):
    resp = env.client.post("/api/integrations/google/connect", headers=env.h(MAYA),
                           params={"leave_events": True} if leave_events else {})
    assert resp.status_code == 200, resp.text
    return {k: v[0] for k, v in parse_qs(urlsplit(resp.json()["authorize_url"]).query).items()}


def switch_on(env, fake, scope=WRITE):
    fake.scope = scope
    return _callback(env.client, "google", code=CODE, state=ask(env)["state"]).headers["location"]


def switch_off(env):
    resp = env.client.delete(OFF, headers=env.h(MAYA))
    assert resp.status_code == 200, resp.text
    return next(s for s in resp.json() if s["source"] == "calendar")["live_calendar"]["leave"]


def approved(env, start=MON, end=None, **extra):
    request = env.request(MAYA, "annual", start, end, **extra)
    resp = env.approve(SARAH, request)
    assert resp.status_code == 200, resp.text
    return request


def cancelled(env, request):
    assert env.act(MAYA, request, "cancel").status_code == 200
    assert env.act(SARAH, request, "cancellation", approve=True).status_code == 200


def corrected(env, request, action, **body):
    with pytest.MonkeyPatch.context() as later:  # HR corrects leave that has started
        later.setattr("app.modules.timesheets.router.business_today", lambda: date(2027, 2, 1))
        resp = env.client.post("/api/timesheets/leave-corrections", headers=env.h(NADIA), json={
            "leave_request_id": request["id"], "action": action, "reason": "Private: HR words", **body})
    assert resp.status_code == 200, resp.text


def leave_state(env):
    return live_state(env)["leave"]


def statuses(env):
    return [r["status"] for r in leave_state(env)["requests"]]


def shown(fake):
    """What the calendar shows of ours: first day or start, and end."""
    return sorted(
        tuple(e[k].get("date") or e[k]["dateTime"] for k in ("start", "end"))
        for e in fake.events.values() if is_leave_event(e["id"]) and e["status"] != "cancelled")


def rows(env):
    env.db.expire_all()
    return env.db.query(CalendarLeaveEvent).all()


def release(env):
    """As if the ten seconds for a request that may still arrive were over."""
    env.db.query(CalendarLeaveSwitch).update({"writing_until": None})
    env.db.commit()


ONE_DAY = [("2027-01-11", "2027-01-12")]


# ---------- The switch ----------


def test_us24_off_by_default_and_reading_stays_read_only(env, google):
    assert "readonly" in ask(env, False)["scope"]
    connect(env)
    approved(env)
    google.calls.clear()
    sync(env)
    assert google.paths() == ["token", "events"]
    assert leave_state(env) == {"enabled": False, "last_sync_at": None, "last_attempt_at": None,
                                "last_error_code": None, "recovery_action": None, "requests": []}


def test_us24_the_switch_needs_a_connection_and_a_login(env, google):
    url = "/api/integrations/google/connect?leave_events=true"
    assert env.client.post(url).status_code == 401 and env.client.delete(OFF).status_code == 401
    assert env.client.post(url, headers=env.h(MAYA)).status_code == 409
    assert env.client.delete(OFF, headers=env.h(MAYA)).status_code == 200 and google.calls == []


def test_us24_turning_it_on_asks_for_the_write_scope_only(env, google):
    connect(env)
    query = ask(env)
    assert (query["scope"], query["access_type"], query["prompt"]) == (WRITE, "offline", "consent")
    assert leave_state(env)["enabled"] is False  # not before Google's answer
    assert switch_on(env, google) == f"{APP}/?connected=google" and leave_state(env)["enabled"] is True
    google.put("m")
    assert sync(env) == {"imported": 1}  # the write scope reads as well


@pytest.mark.parametrize("answer,code", [
    ({"error": "access_denied"}, "denied"), ({"scope": READ}, "leave_scope"), ({"scope": "openid"}, "scope")])
def test_us24_declining_keeps_reading(env, google, answer, code):
    connect(env)
    before = connections(env)[0].connection_id
    state = ask(env)["state"]
    if "error" in answer:
        resp = _callback(env.client, "google", state=state, **answer)
    else:
        google.scope = answer["scope"]
        resp = _callback(env.client, "google", code=CODE, state=state)
    assert resp.headers["location"] == f"{APP}/?connect_error={code}"
    assert connections(env)[0].connection_id == before and leave_state(env)["enabled"] is False
    google.put("m")
    assert sync(env) == {"imported": 1}


def test_us24_a_wider_grant_does_not_turn_it_on(env, google):
    google.scope = f"{READ} {WRITE}"
    connect(env)
    assert leave_state(env)["enabled"] is False


def test_us24_connecting_again_keeps_the_switch(env, writing):
    assert ask(env, False)["scope"] == f"{READ} {WRITE}"
    connect(env)
    assert leave_state(env)["enabled"] is True


@pytest.mark.parametrize("down", ["ended", "503"])
@pytest.mark.parametrize("allowed", [True, False])
def test_us24_connecting_again_does_not_forget_what_must_be_removed(env, writing, down, allowed):
    request = approved(env)
    sync(env)
    kind, answer = {"ended": ("token", httpx.Response(400, json={"error": "invalid_grant"})),
                    "503": ("delete", httpx.Response(503))}[down]
    writing.answers[kind] = answer
    assert switch_off(env)["requests"]
    writing.answers.clear()
    assert ask(env, False)["scope"] == f"{READ} {WRITE}"  # the person can untick the second
    writing.scope = WRITE if allowed else READ
    assert connect(env) == f"{APP}/?connected=google"
    state = leave_state(env)
    left = [{"leave_request_id": request["id"], "status": "pending"}]
    assert (state["enabled"], state["requests"]) == (False, left)
    writing.put("m")
    assert sync(env) == {"imported": 1}  # reading works either way
    state = leave_state(env)
    if allowed:
        assert shown(writing) == [] and state["requests"] == [] and state["recovery_action"] is None
        assert ask(env, False)["scope"] == READ
    else:
        assert shown(writing) == ONE_DAY and state["requests"] == left
        assert (state["last_error_code"], state["recovery_action"]) == ("google_permission", "reconnect_calendar")
        writing.scope = WRITE
        connect(env)
        sync(env)
        assert shown(writing) == [] and leave_state(env)["requests"] == []


def test_us24_connecting_again_without_writing_turns_the_switch_off(env, writing):
    approved(env)
    sync(env)
    writing.scope = READ
    assert connect(env) == f"{APP}/?connected=google"
    state = leave_state(env)
    assert (state["enabled"], state["recovery_action"], len(state["requests"])) == (False, "reconnect_calendar", 1)
    assert sync(env) == {} and shown(writing) == ONE_DAY


def test_us24_a_late_write_of_the_old_access_is_still_waited_for(env, writing):
    approved(env)
    env.h(MAYA)
    writing.hooks["insert"] = lambda: connect(env)
    sync(env)
    switch_off(env)
    assert shown(writing) == ONE_DAY and len(rows(env)) == 1
    release(env)
    sync(env)
    assert shown(writing) == [] and rows(env) == []


# ---------- What is written ----------


def test_us24_the_decision_never_calls_google(env, writing):
    writing.answers = dict.fromkeys(("token", "own", "insert"), httpx.ConnectError(PROVIDER_TEXT))
    first, second = approved(env, MON, WED), approved(env, date(2027, 1, 18))
    cancelled(env, second)
    corrected(env, first, "remove_days", days=[TUE2.isoformat()])
    assert writing.calls == []
    assert statuses(env) == ["pending"]


def test_us24_approved_leave_is_written_once_and_says_nothing_private(env, writing):
    request = approved(env)
    assert statuses(env) == ["pending"]
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"]
    body = json.loads(next(c for c in writing.calls if c.method == "POST" and c.url.path.endswith("events")).content)
    event_id = "event" + request["id"].replace("-", "") + "20270111"
    assert body == {
        "id": event_id, "status": "confirmed", "summary": "Out of office",
        "start": {"date": "2027-01-11"}, "end": {"date": "2027-01-12"}, "visibility": "private",
        "transparency": "opaque", "reminders": {"useDefault": False},
        "extendedProperties": {"private": {"entryOwner": env.uid(MAYA)}}}
    writing.calls.clear()
    sync(env)
    assert writing.writes() == []  # nothing differs, nothing is sent


def test_us24_the_smallest_set_of_entries(env, writing):
    env.db.add(LeaveHoliday(day=TUE2, name="Test holiday"))
    env.db.commit()
    approved(env, THU, WED)  # Thursday to Wednesday, over a weekend and a holiday
    approved(env, date(2027, 1, 18), part="morning")
    approved(env, date(2027, 1, 19), part="custom", start_time="10:00", end_time="12:00")
    sync(env)
    assert shown(writing) == [
        ("2027-01-07", "2027-01-09"), ("2027-01-11", "2027-01-12"), ("2027-01-13", "2027-01-14"),
        ("2027-01-18T09:00:00+05:30", "2027-01-18T13:00:00+05:30"),
        ("2027-01-19T10:00:00+05:30", "2027-01-19T12:00:00+05:30")]
    assert statuses(env) == ["written"] * 3


def test_us24_cancelling_removes_only_after_it_is_agreed(env, writing):
    request = approved(env)
    sync(env)
    assert env.act(MAYA, request, "cancel").status_code == 200
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"]
    assert env.act(SARAH, request, "cancellation", approve=True).status_code == 200
    assert statuses(env) == ["pending"]
    sync(env)
    assert shown(writing) == [] and rows(env) == [] and statuses(env) == []


def test_us24_days_removed_by_hr_split_the_entry(env, writing):
    request = approved(env, MON, date(2027, 1, 15))
    sync(env)
    corrected(env, request, "remove_days", days=["2027-01-13"])
    assert statuses(env) == ["pending"]
    sync(env)
    assert shown(writing) == [("2027-01-11", "2027-01-13"), ("2027-01-14", "2027-01-16")]
    corrected(env, request, "remove_days", days=["2027-01-11"])
    sync(env)
    assert shown(writing) == [("2027-01-12", "2027-01-13"), ("2027-01-14", "2027-01-16")]
    corrected(env, request, "cancel")
    sync(env)
    assert shown(writing) == [] and rows(env) == []


def test_us24_leave_that_is_over_is_not_added_but_kept_right(env, writing, monkeypatch):
    old, running = approved(env, MON, WED), approved(env, date(2027, 1, 21), date(2027, 1, 26))
    monkeypatch.setattr(service, "business_today", lambda: date(2027, 1, 25))
    sync(env)
    # The running leave is written whole; the old one, from before the switch, is not.
    assert shown(writing) == [("2027-01-21", "2027-01-23"), ("2027-01-25", "2027-01-27")]
    monkeypatch.setattr(service, "business_today", lambda: MON)
    sync(env)
    monkeypatch.setattr(service, "business_today", lambda: date(2027, 1, 25))
    writing.calls.clear()
    sync(env)
    assert len(shown(writing)) == 3 and writing.writes() == []  # time passing changes nothing
    assert [r["leave_request_id"] for r in leave_state(env)["requests"]] == [running["id"]]
    corrected(env, old, "remove_days", days=[TUE2.isoformat()])
    sync(env)
    assert shown(writing)[:2] == [("2027-01-11", "2027-01-12"), ("2027-01-13", "2027-01-14")]


# ---------- Repair ----------


@pytest.mark.parametrize("keeps", [True, False])
def test_us24_a_deleted_entry_comes_back(env, writing, keeps):
    approved(env)
    sync(env)
    writing.keeps_deleted_ids = keeps
    writing.delete(rows(env)[0].event_id)
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"] and len(rows(env)) == 1


@pytest.mark.parametrize("change", [
    {"summary": "Beach"}, {"start": {"date": "2027-01-10"}}, {"visibility": "public"}, {"transparency": "transparent"},
    {"start": {"dateTime": "2027-01-11T09:00:00+05:30"}}, {"start": None}, {"recurrence": ["RRULE:FREQ=DAILY"]}])
def test_us24_a_changed_entry_is_set_back_and_leave_never_follows_it(env, writing, change):
    request = approved(env)
    sync(env)
    before = env.annual(MAYA)
    event_id = rows(env)[0].event_id
    writing.events[event_id].update(change, description="My own note", colorId="3", attendees=[{"email": "a@b.c"}])
    if change.get("start", True):
        writing.changes.append((writing.version + 1, event_id))
    sync(env)
    event = writing.events[event_id]
    assert (event["description"], event["colorId"], event["attendees"]) == ("My own note", "3", [{"email": "a@b.c"}])
    assert shown(writing) == ONE_DAY and event["summary"] == "Out of office" and "recurrence" not in event
    assert (event["visibility"], event["transparency"]) == ("private", "opaque")
    env.db.expire_all()
    assert env.db.get(LeaveRequest, request["id"]).status == "approved" and env.annual(MAYA) == before


def test_us24_colours_and_times_in_another_zone_are_left_alone(env, writing):
    approved(env, part="morning")
    sync(env)
    event = writing.events[rows(env)[0].event_id]
    event.update(colorId="3", description="My own note", start={"dateTime": "2027-01-11T03:30:00Z"})
    del event["transparency"]  # Google leaves a default out
    writing.calls.clear()
    sync(env)
    assert writing.writes() == [] and event["colorId"] == "3"


def test_us24_a_lost_answer_makes_no_second_entry(env, writing):
    approved(env)
    usual = writing.handle

    def lost(request):
        writing.answers.clear()
        usual(request)
        raise httpx.ReadTimeout(PROVIDER_TEXT)

    writing.answers["insert"] = lost
    sync(env)
    assert statuses(env) == ["failed"] and rows(env)[0].attempts == 1
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"] and rows(env)[0].attempts == 0


def test_us24_a_lost_table_makes_no_second_entry(env, writing):
    request = approved(env)
    sync(env)
    env.db.query(CalendarLeaveEvent).delete()
    env.db.commit()
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"]
    env.db.query(CalendarLeaveEvent).delete()
    env.db.commit()
    cancelled(env, request)
    sync(env)
    assert shown(writing) == []


def test_us24_only_our_own_entries_are_ever_changed(env, writing):
    writing.put("mine", MON, title="Out of office")
    theirs = "event" + "0" * 32 + "20270111"
    writing.put(theirs, MON, extendedProperties={"private": {"entryOwner": "someone-else"}})
    writing.put("copy", MON, extendedProperties={"private": {"entryOwner": env.uid(MAYA)}})
    writing.put(theirs + "0", MON, extendedProperties={"private": {"entryOwner": env.uid(MAYA)}})
    writing.filters = False  # even if Google returned other entries as well
    before = json.dumps(writing.events)
    sync(env)
    switch_off(env)
    assert writing.writes() == [] and json.dumps(writing.events) == before


# ---------- Reading ----------


def test_us24_our_entries_never_become_suggestions(env, writing):
    approved(env, TUE + timedelta(days=7), part="morning")
    sync(env)
    event = next(iter(writing.events.values()))
    # The worst case: a timed entry in the period that is read, to which the person added guests.
    slot = {k: {"dateTime": f"{TUE}T{t}:00+05:30"} for k, t in (("start", "09:00"), ("end", "13:00"))}
    event.update(slot, attendees=[{"self": True, "responseStatus": "accepted"}])
    writing.expired = True
    writing.answers["own"] = httpx.Response(500)  # so that it is not set back first
    assert sync(env) == {} and meetings(env) == []
    writing.changes.append((writing.version, event["id"]))
    assert sync(env) == {} and meetings(env) == []
    assert imported(env, vevent(event["iCalUID"], title="Out of office")) == {"skipped_not_invited": 1}
    assert meetings(env) == []


# ---------- Failures and time ----------


@pytest.mark.parametrize("kind,answer,code,action", [
    ("own", httpx.Response(500, text=PROVIDER_TEXT), "google_unavailable", "try_again_later"),
    ("own", httpx.Response(200, json={}), "google_unavailable", "try_again_later"),
    ("own", httpx.Response(410, json={}), "google_unavailable", "try_again_later"),
    ("insert", httpx.Response(410, json={}), "google_unavailable", "try_again_later"),
    ("insert", httpx.Response(401, json={"error": {"message": PROVIDER_TEXT}}), "google_access_ended", "reconnect_calendar"),
    ("insert", httpx.Response(403, json={"error": {"errors": [{"reason": "insufficientPermissions"}], "message": PROVIDER_TEXT}}),
     "google_permission", "reconnect_calendar"),
    ("insert", httpx.Response(429, text=PROVIDER_TEXT), "google_rate_limited", "try_again_later"),
    ("insert", httpx.Response(400, text=PROVIDER_TEXT), "google_setup", "ask_it"),
    ("insert", RuntimeError(PROVIDER_TEXT), "unexpected", "try_again"),
])
def test_us24_a_failure_is_shown_and_the_retry_works(env, writing, caplog, kind, answer, code, action):
    caplog.set_level(logging.DEBUG)
    request = approved(env)
    writing.put("m")
    writing.answers[kind] = answer
    assert sync(env) == {"imported": 1}  # reading did not notice
    state = leave_state(env)
    assert (state["last_error_code"], state["recovery_action"], state["last_sync_at"]) == (code, action, None)
    assert state["requests"] == [
        {"leave_request_id": request["id"], "status": "pending" if code == "unexpected" else "failed"}]
    assert live_state(env)["last_error_code"] is None
    env.db.expire_all()
    assert env.db.get(LeaveRequest, request["id"]).status == "approved"
    stored = str([vars(r) for r in (*rows(env), *env.db.query(SyncState))])
    assert PROVIDER_TEXT not in caplog.text + stored + json.dumps(sources(env))
    assert not [s for s in SECRETS if s in caplog.text + stored]
    writing.answers.clear()
    release(env)
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"] and leave_state(env)["last_error_code"] is None


def test_us24_one_refused_entry_does_not_stop_the_others(env, writing):
    approved(env)
    approved(env, date(2027, 1, 18))
    writing.answers["insert"] = lambda r: httpx.Response(400) if b"20270111" in r.content else None
    sync(env)
    assert shown(writing) == [("2027-01-18", "2027-01-19")] and sorted(statuses(env)) == ["failed", "written"]


def test_us24_an_expired_access_stops_before_writing(env, writing):
    approved(env)
    writing.answers["token"] = httpx.Response(400, json={"error": "invalid_grant"})
    sync(env, 409)
    assert writing.paths() == ["token"] and statuses(env) == ["pending"]
    writing.answers.clear()
    connect(env)
    sync(env)
    assert statuses(env) == ["written"]


def test_us24_reading_goes_first_and_both_share_the_limit(env, writing, monkeypatch):
    monkeypatch.setattr(google_calendar, "LIMIT_SECONDS", 1.2)
    approved(env)
    writing.put("m")
    writing.hooks["own"] = lambda: time.sleep(3)
    headers, started = env.h(MAYA), time.monotonic()
    assert env.client.post(SYNC, headers=headers).json()["imported"] == 1
    assert time.monotonic() - started < 2.5  # Google alone would have taken 3
    assert env.db.query(CalendarLeaveSwitch).one().writing_until
    assert leave_state(env)["last_error_code"] == "google_unavailable"
    env.db.query(CalendarLeaveSwitch).update({"writing_until": datetime.now(timezone.utc) + timedelta(minutes=1)})
    env.db.commit()
    writing.calls.clear()
    sync(env)  # the abandoned request may still arrive: nobody else writes until then
    assert writing.paths() == ["token", "events"]
    release(env)
    writing.hooks["events"] = lambda: time.sleep(0.9)
    writing.calls.clear()
    sync(env)  # reading took nearly all of the time: writing waits
    assert writing.paths() == ["token", "events"]
    sync(env)
    assert shown(writing) == ONE_DAY


def test_us24_my_timesheet_writes_at_most_every_15_minutes(env, writing):
    approved(env)
    open_week(env.client, env.h(MAYA))
    assert shown(writing) == ONE_DAY
    writing.calls.clear()
    open_week(env.client, env.h(MAYA))
    assert writing.calls == []
    make_due(env)
    writing.answers["own"] = httpx.ConnectError(PROVIDER_TEXT)
    open_week(env.client, env.h(MAYA))  # opens whatever Google does
    assert len(writing.calls) == 4 and leave_state(env)["last_error_code"] == "google_unavailable"


def test_us24_nothing_is_open_in_the_database_while_google_answers(env, writing):
    approved(env)
    env.db.commit()
    seen = []

    def look():
        seen.append([s for s in _sessions.values() if s.in_transaction()])

    writing.hooks.update(own=look, insert=look)
    headers = env.h(MAYA)
    env.db.commit()
    assert env.client.post(SYNC, headers=headers).status_code == 200
    assert seen == [[], []]


# ---------- Switching off, disconnecting, leaving ----------


def test_us24_switching_off_removes_what_we_wrote_and_keeps_reading(env, writing):
    approved(env)
    sync(env)
    state = switch_off(env)
    assert (state["enabled"], state["requests"], shown(writing), rows(env)) == (False, [], [], [])
    writing.put("m")
    writing.calls.clear()
    assert sync(env) == {"imported": 1} and writing.paths() == ["token", "events"]
    assert ask(env, False)["scope"] == READ


def test_us24_switching_off_while_google_is_down_is_finished_later(env, writing):
    request = approved(env)
    sync(env)
    writing.answers["delete"] = httpx.Response(503)
    state = switch_off(env)
    assert (state["enabled"], state["recovery_action"]) == (False, "try_again_later")
    assert state["requests"] == [{"leave_request_id": request["id"], "status": "failed"}]
    writing.answers.clear()
    sync(env)
    assert shown(writing) == [] and leave_state(env)["requests"] == []


@pytest.mark.parametrize("answer", [404, 410])
def test_us24_deleting_what_is_already_gone_is_done(env, writing, answer):
    approved(env)
    sync(env)
    writing.answers["delete"] = httpx.Response(answer, json={})
    state = switch_off(env)
    assert (state["requests"], state["last_error_code"], rows(env)) == ([], None, [])


def test_us24_switching_off_while_a_write_is_under_way(env, writing):
    approved(env)
    env.h(MAYA)
    writing.hooks["insert"] = lambda: switch_off(env)
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["pending"]  # still known, so still removed
    sync(env)
    assert shown(writing) == [] and statuses(env) == []


def test_us24_the_privacy_switch_stops_writing_too(env, writing):
    approved(env)
    sync(env)
    approved(env, date(2027, 1, 18))
    privacy(env)
    writing.calls.clear()
    sync(env, 409)
    open_week(env.client, env.h(MAYA))
    assert writing.calls == [] and leave_state(env)["recovery_action"] == "turn_on_collection"


@pytest.mark.parametrize("later", ["switch", "button", "timesheet"])
def test_us24_with_collection_off_our_entries_can_still_be_removed(env, writing, later):
    approved(env)
    sync(env)
    privacy(env)
    writing.answers["delete"] = httpx.Response(503)
    writing.calls.clear()
    state = switch_off(env)
    assert (state["last_error_code"], state["recovery_action"]) == ("google_unavailable", "try_again_later")
    writing.answers.clear()
    if later == "switch":
        switch_off(env)
    elif later == "button":
        sync(env, 409)  # reading is still refused
    else:
        open_week(env.client, env.h(MAYA))
        assert shown(writing) == ONE_DAY  # not within 15 minutes
        env.db.query(SyncState).update({"last_attempt_at": datetime.now(timezone.utc) - timedelta(minutes=16)})
        env.db.commit()
        open_week(env.client, env.h(MAYA))
    assert shown(writing) == [] and leave_state(env)["requests"] == []
    assert "events" not in [p for p, c in zip(writing.paths(), writing.calls)
                            if "privateExtendedProperty" not in c.url.params]  # nothing of theirs was read
    writing.calls.clear()
    open_week(env.client, env.h(MAYA))
    assert writing.calls == []


def test_us24_ended_access_with_collection_off_says_what_comes_first(env, writing):
    approved(env)
    sync(env)
    privacy(env)
    writing.answers["token"] = httpx.Response(400, json={"error": "invalid_grant"})
    state = switch_off(env)
    assert (state["last_error_code"], state["recovery_action"]) == ("google_access_ended", "turn_on_collection")


def test_us24_disconnecting_leaves_the_entries_and_connecting_again_repairs(env, writing):
    approved(env)
    goes = approved(env, date(2027, 1, 18))
    sync(env)
    writing.calls.clear()
    disconnect(env)
    assert writing.paths() == ["revoke"] and len(shown(writing)) == 2
    assert rows(env) == [] and env.db.query(SyncState).filter_by(source="google_leave").count() == 0
    cancelled(env, goes)
    writing.scope = READ
    connect(env)
    assert leave_state(env)["enabled"] is False  # a new start: off again
    switch_on(env, writing)
    sync(env)
    assert shown(writing) == ONE_DAY and statuses(env) == ["written"]


def test_us24_consent_that_arrives_after_a_disconnect_does_not_connect_again(env, google):
    connect(env)
    state = ask(env)["state"]
    disconnect(env)  # in another tab
    google.scope = WRITE
    assert _callback(env.client, "google", code=CODE, state=state).headers["location"] == f"{APP}/?connect_error=state"
    assert connections(env) == [] and leave_state(env)["enabled"] is False


def test_us24_another_google_account_gets_the_leave_that_is_not_over(env, writing):
    approved(env)
    sync(env)
    writing.events = {}
    connect(env)
    assert statuses(env) == ["pending"]
    sync(env)
    assert shown(writing) == ONE_DAY


def test_us24_a_disconnect_during_a_write_stores_nothing(env, writing):
    approved(env)
    env.h(MAYA)
    writing.hooks["insert"] = lambda: disconnect(env)
    sync(env)
    assert connections(env) == [] and rows(env) == []


def test_us24_leaving_the_company_deletes_token_and_table(env, writing):
    approved(env)
    sync(env)
    _deactivate(env, MAYA)
    assert connections(env) == [] and rows(env) == [] and len(shown(writing)) == 1


# ---------- Who sees what ----------


def test_us24_only_the_person_sees_it_and_nothing_private_leaves(env, writing, caplog):
    caplog.set_level(logging.DEBUG)
    approved(env)
    sync(env)
    for other in (DANIEL, SARAH, NADIA, ELENA):
        assert live_state(env, other)["leave"]["requests"] == []
        assert env.client.delete(OFF, headers=env.h(other)).status_code == 200
    assert leave_state(env)["enabled"] is True and len(shown(writing)) == 1
    switch_off(env)
    env.db.expire_all()
    audit = env.db.query(SecurityAuditLog).filter(SecurityAuditLog.event_type.like("calendar.leave%")).all()
    assert sorted((a.event_type, a.actor_user_id) for a in audit) == [
        ("calendar.leave_events_off", env.uid(MAYA)), ("calendar.leave_events_on", env.uid(MAYA))]
    sent = "".join(c.content.decode() for c in writing.calls if c.url.host == "www.googleapis.com").lower()
    assert SECRET.lower() not in sent and not [w for w in ("annual", "surge", "http", "description") if w in sent]
    assert not [s for s in SECRETS if s in caplog.text + str([(a.detail, a.metadata_json) for a in audit])]
