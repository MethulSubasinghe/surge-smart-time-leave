"""
Phase 5: employee .ics calendar import (US16, TC-18).

Memberships are inserted directly (back-dated), like the Phase 4 webhook tests. The seeded project
code is read from the database so the test survives the Phase 6 Atlas -> Nova rename.
"""

from datetime import datetime, timedelta, timezone

import pytest
from conftest import _auth, _login

from app.core.dates import BUSINESS_TZ, business_today
from app.modules.identity.models import DepartmentCode, User
from app.modules.integrations.models import ActivityLog
from app.modules.integrations.service import CALENDAR_MAX_BYTES
from app.modules.projects.models import Project, ProjectMembership, ProjectStatus

URL = "/api/integrations/calendar/import"
MAYA = "maya.fernando@surge.global"
DAY = business_today() - timedelta(days=3)
D = DAY.strftime("%Y%m%d")


@pytest.fixture()
def world(test_env):
    client, SessionLocal = test_env
    db = SessionLocal()
    users = {u.email.split("@")[0]: u for u in db.query(User).all()}
    maya, alex, tech = users["maya.fernando"], users["alex.rivera"], users["tech.manager"]
    atlas = db.query(Project).filter_by(code="TECH-ATLAS").one()
    orbit = Project(
        code="TECH-ORBIT",
        name="Orbit",
        department_code=DepartmentCode.TECHNOLOGY.value,
        department_name="Technology",
        status=ProjectStatus.ACTIVE.value,
        created_by_user_id=tech.id,
        project_manager_id=alex.id,
        justification="Test project",
    )
    db.add(orbit)
    db.flush()
    since = business_today() - timedelta(days=30)
    for project in (atlas, orbit):
        db.add(ProjectMembership(project_id=project.id, user_id=maya.id, start_date=since, created_by_user_id=tech.id))
    db.commit()
    ids = {"maya": maya.id, "atlas": atlas.id, "orbit": orbit.id}
    names = {"atlas_code": atlas.code, "atlas_name": atlas.name, "orbit_code": orbit.code}
    db.close()
    maya_hdrs = _auth(_login(client, MAYA)["access_token"])
    yield client, SessionLocal, ids, names, maya_hdrs


def _vevent(uid: str, *lines: str) -> str:
    return "\r\n".join(["BEGIN:VEVENT", f"UID:{uid}", "DTSTAMP:20261201T000000Z", *lines, "END:VEVENT"])


def _ics(n: dict) -> bytes:
    me = "ATTENDEE;CN=Maya;PARTSTAT={}:MAILTO:Maya.Fernando@Surge.Global"
    other = "ATTENDEE;PARTSTAT=ACCEPTED:mailto:someone.else@example.test"
    events = [
        # Floating time (no TZ): read as Asia/Colombo. Project code in the title -> matched.
        _vevent("accepted", f"DTSTART:{D}T140000", f"DTEND:{D}T153000", f"SUMMARY:{n['atlas_code']} client call", me.format("ACCEPTED"), other),
        _vevent("declined", f"DTSTART:{D}T160000Z", f"DTEND:{D}T163000Z", "SUMMARY:Orbit planning", me.format("DECLINED")),
        # No PARTSTAT at all = NEEDS-ACTION; no project in the text.
        _vevent("unanswered", f"DTSTART:{D}T050000Z", f"DTEND:{D}T053000Z", "SUMMARY:Weekly sync", "ATTENDEE:mailto:maya.fernando@surge.global"),
        # Both codes -> ambiguous.
        _vevent("tentative", f"DTSTART:{D}T060000Z", f"DTEND:{D}T063000Z", f"SUMMARY:{n['atlas_code']} / {n['orbit_code']} sync", me.format("TENTATIVE")),
        _vevent("cancelled", "STATUS:CANCELLED", f"DTSTART:{D}T070000Z", f"DTEND:{D}T073000Z", f"SUMMARY:{n['atlas_code']} retro", me.format("ACCEPTED")),
        _vevent("all-day", f"DTSTART;VALUE=DATE:{D}", f"SUMMARY:{n['atlas_code']} offsite", me.format("ACCEPTED")),
        # TZID: 09:00 New York (EST in winter, UTC-5) = 14:00 UTC.
        _vevent("tzid", f"DTSTART;TZID=America/New_York:{D}T090000", f"DTEND;TZID=America/New_York:{D}T100000", f"SUMMARY:{n['atlas_code']} standup", me.format("ACCEPTED")),
        # No DTEND but DURATION; project NAME in the description; over-long UID gets hashed.
        _vevent("u" * 300, f"DTSTART:{D}T110000Z", "DURATION:PT45M", "SUMMARY:Lunch and learn", f"DESCRIPTION:Agenda: {n['atlas_name']} roadmap", me.format("ACCEPTED")),
        _vevent("no-end", f"DTSTART:{D}T120000Z", "SUMMARY:Open-ended", me.format("ACCEPTED")),
        _vevent("not-invited", f"DTSTART:{D}T080000Z", f"DTEND:{D}T083000Z", "SUMMARY:Other team", other),
        # Organizer but not an attendee -> accepted. A code with a suffix must not match (word boundary).
        _vevent("organizer", f"DTSTART:{D}T090000Z", f"DTEND:{D}T093000Z", f"SUMMARY:1:1 about {n['atlas_code']}X", "ORGANIZER:mailto:MAYA.FERNANDO@surge.global", other),
        _vevent("broken", "DTSTART:NOT-A-DATE", "SUMMARY:Broken", me.format("ACCEPTED")),
    ]
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", *events, "END:VCALENDAR", ""]).encode()


def _upload(client, hdrs, data: bytes, name: str = "cal.ics", ctype: str = "text/calendar"):
    return client.post(URL, headers=hdrs, files={"file": (name, data, ctype)})


def _rows(SessionLocal) -> dict[str, ActivityLog]:
    db = SessionLocal()
    rows = {r.external_event_id.split(":")[2]: r for r in db.query(ActivityLog).all()}
    db.close()
    return rows


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=timezone.utc)


def test_import_rules_and_reimport_without_duplicates(world):
    client, SessionLocal, ids, names, maya_hdrs = world
    resp = _upload(client, maya_hdrs, _ics(names))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "imported": 6,
        "updated": 0,
        "unchanged": 0,
        "skipped_cancelled": 1,
        "skipped_all_day": 1,
        "skipped_declined": 1,
        "skipped_not_invited": 1,
        "skipped_no_end": 1,
        "skipped_invalid": 1,
    }

    rows = _rows(SessionLocal)
    hashed = next(k for k in rows if len(k) == 64)
    assert set(rows) == {"accepted", "unanswered", "tentative", "tzid", "organizer", hashed}
    assert all(len(r.external_event_id) <= 255 for r in rows.values())
    assert all(r.source == "calendar" and r.event_type == "meeting" and r.user_id == ids["maya"] for r in rows.values())

    # Floating 14:00-15:30 Colombo (UTC+5:30) -> 08:30-10:00 UTC.
    acc = rows["accepted"]
    expected_start = datetime(DAY.year, DAY.month, DAY.day, 14, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    assert expected_start == _utc(8, 30)
    assert (acc.occurred_at.replace(tzinfo=timezone.utc), acc.ends_at.replace(tzinfo=timezone.utc)) == (_utc(8, 30), _utc(10))
    assert (acc.response, acc.match_status, acc.project_id) == ("accepted", "matched", ids["atlas"])
    assert acc.resource_ref == names["atlas_code"] and acc.detail == f"{names['atlas_code']} client call"
    assert acc.external_event_id == f"calendar:{ids['maya']}:accepted:{_utc(8, 30).isoformat()}"

    tz = rows["tzid"]
    assert tz.occurred_at.replace(tzinfo=timezone.utc) == _utc(14) and tz.ends_at.replace(tzinfo=timezone.utc) == _utc(15)
    assert tz.match_status == "matched"

    dur = rows[hashed]
    assert dur.ends_at.replace(tzinfo=timezone.utc) == _utc(11, 45)
    assert (dur.match_status, dur.project_id) == ("matched", ids["atlas"])  # name in DESCRIPTION

    assert (rows["unanswered"].response, rows["unanswered"].match_status) == ("needs-action", "needs_project")
    assert (rows["tentative"].response, rows["tentative"].match_status, rows["tentative"].project_id) == ("tentative", "ambiguous", None)
    assert (rows["organizer"].response, rows["organizer"].match_status) == ("accepted", "needs_project")

    # The employee resolves one needs_project row; re-import must not overwrite that choice.
    resp = client.post(
        f"/api/integrations/evidence/{rows['unanswered'].id}/assign", headers=maya_hdrs, json={"project_id": ids["orbit"]}
    )
    assert resp.status_code == 200, resp.text

    # TC-18: second import -> no duplicates; only still-unconfirmed rows are refreshed.
    resp = _upload(client, maya_hdrs, _ics(names))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["imported"], body["updated"], body["unchanged"]) == (0, 2, 4)
    again = _rows(SessionLocal)
    assert len(again) == 6
    assert (again["unanswered"].project_id, again["unanswered"].match_status) == (ids["orbit"], "matched")

    # Meeting titles stay with the employee: the manager-safe view carries none of them.
    alex_hdrs = _auth(_login(client, "alex.rivera@surge.global")["access_token"])
    week = DAY - timedelta(days=(DAY.weekday() - 5) % 7)
    resp = client.get(
        "/api/integrations/evidence-presence", headers=alex_hdrs, params={"user_id": ids["maya"], "week_start": week.isoformat()}
    )
    assert resp.status_code == 200, resp.text
    assert "client call" not in resp.text and "standup" not in resp.text and "detail" not in resp.text


def test_privacy_off_stores_nothing(world):
    client, SessionLocal, _, names, maya_hdrs = world
    resp = client.put("/api/auth/me/privacy", headers=maya_hdrs, json={"calendar_enabled": False})
    assert resp.status_code == 200, resp.text
    resp = _upload(client, maya_hdrs, _ics(names))
    assert resp.status_code == 409
    assert "privacy" in resp.json()["detail"]
    assert _rows(SessionLocal) == {}


def test_oversize_and_non_calendar_uploads_are_refused(world):
    client, SessionLocal, _, _, maya_hdrs = world
    # Garbage of limit+1 bytes: 413 proves the size is checked before parsing.
    assert _upload(client, maya_hdrs, b"x" * (CALENDAR_MAX_BYTES + 1)).status_code == 413
    assert _upload(client, maya_hdrs, b"not a calendar", "notes.txt", "text/plain").status_code == 400
    assert _upload(client, maya_hdrs, b"\x89PNG\r\n\x1a\n\x00\x00", "pic.png", "image/png").status_code == 400
    bare_event = _vevent("x", f"DTSTART:{D}T090000Z", f"DTEND:{D}T100000Z", "ATTENDEE:mailto:maya.fernando@surge.global")
    assert _upload(client, maya_hdrs, bare_event.encode()).status_code == 400  # parses as an Event, not a Calendar
    assert _rows(SessionLocal) == {}


def test_import_requires_login(world):
    client, SessionLocal, _, names, _ = world
    assert _upload(client, {}, _ics(names)).status_code == 401
    assert _rows(SessionLocal) == {}


def _cal(*events: str) -> bytes:
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", *events, "END:VCALENDAR", ""]).encode()


def test_malformed_fields_and_withdrawn_meetings(world):
    client, SessionLocal, _, _, maya_hdrs = world
    me = "ATTENDEE;PARTSTAT={}:mailto:maya.fernando@surge.global"
    slot = [f"DTSTART:{D}T050000Z", f"DTEND:{D}T053000Z", "SUMMARY:Weekly sync"]
    first = _cal(
        _vevent("w1", *slot, me.format("ACCEPTED")),
        _vevent("w2", *slot, me.format("TENTATIVE")),
        _vevent("w3", *slot, me.format("NEEDS-ACTION")),
        # Unknown TZID parses as floating -> read as Colombo, not rejected.
        _vevent("mars", f"DTSTART;TZID=Mars/Olympus:{D}T090000", f"DTEND;TZID=Mars/Olympus:{D}T100000", me.format("ACCEPTED")),
        # One bad event must not abort the file: each lands in skipped_*, never a 500.
        _vevent("bad-duration", f"DTSTART:{D}T090000Z", "DURATION:garbage", me.format("ACCEPTED")),
        _vevent("mixed-types", f"DTSTART:{D}T090000Z", f"DTEND;VALUE=DATE:{D}", me.format("ACCEPTED")),
        _vevent("bad-attendee", *slot, "ATTENDEE;PARTSTAT=ACCEPTED:not-an-address", "ORGANIZER:garbage"),
    )
    resp = _upload(client, maya_hdrs, first)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["imported"], body["skipped_invalid"], body["skipped_not_invited"]) == (4, 2, 1)
    mars = _rows(SessionLocal)["mars"]
    assert mars.occurred_at.replace(tzinfo=timezone.utc) == _utc(3, 30)  # 09:00 Colombo

    # The meetings are later cancelled, declined, or Maya is dropped: the unconfirmed rows are marked, not duplicated.
    second = _cal(
        _vevent("w1", "STATUS:CANCELLED", *slot, me.format("ACCEPTED")),
        _vevent("w2", *slot, me.format("DECLINED")),
        _vevent("w3", *slot, "ATTENDEE;PARTSTAT=ACCEPTED:mailto:someone.else@example.test"),
    )
    resp = _upload(client, maya_hdrs, second)
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 3
    rows = _rows(SessionLocal)
    assert len(rows) == 4
    assert [rows[k].response for k in ("w1", "w2", "w3")] == ["cancelled", "declined", "declined"]
