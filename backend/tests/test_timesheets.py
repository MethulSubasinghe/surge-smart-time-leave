"""Weekly timesheet API (US18, US08, US09): Maya's Tuesday, TC-20 and TC-21."""

from datetime import date, datetime, timedelta, timezone
from itertools import count

import pytest
from conftest import _auth, _login

from app.core.dates import BUSINESS_TZ, business_today
from app.modules.identity.models import SecurityAuditLog, User
from app.modules.integrations.models import ActivityLog
from app.modules.projects.models import Project
from app.modules.timesheets.models import Timesheet, TimesheetLine
from app.modules.timesheets.repository import timesheet_repo
from app.seed import seed_demo_world

WEEK = date(2026, 12, 12)  # Saturday; every day of it is in the past
MON, TUE, WED, THU, FRI = (WEEK + timedelta(days=n) for n in range(2, 7))
_ids = count(1)


def at(day: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)


def log(user_id, project_id, event_type, day, hhmm, *, end=None, response=None, key=None, status_to=None,
        status_from=None, role=None, match_status="matched"):
    source = {"meeting": "calendar", "issue_transition": "jira"}.get(event_type, "github")
    n = next(_ids)
    return ActivityLog(
        source=source,
        # Assignee rows get the real id shape, so the contract's issue-key parsing is exercised.
        external_event_id=(f"jira:{key}:{n}" + (":assignee" if role == "assignee" else "")) if key else f"{source}:test:{n}",
        event_type=event_type,
        resource_ref=key.split("-")[0] if key else "surge-global-pppm/nova",
        occurred_at=at(day, hhmm),
        ends_at=at(day, end) if end else None,
        response=response,
        status_from=status_from,
        status_to=status_to,
        role=role,
        detail="private title",
        user_id=user_id,
        project_id=project_id,
        match_status=match_status,
    )


@pytest.fixture()
def maya(test_env):
    client, SessionLocal = test_env
    db = SessionLocal()
    seed_demo_world(db)
    ids = {p.code: p.id for p in db.query(Project).all()}
    maya_id = db.query(User).filter_by(email="maya.fernando@surge.global").one().id
    nova, orbit = ids["TECH-NOVA"], ids["TECH-ORBIT"]
    db.add_all([
        log(maya_id, nova, "meeting", TUE, "14:00", end="15:30", response="accepted"),  # NOVA client call
        log(maya_id, orbit, "meeting", TUE, "16:00", end="16:30", response="declined"),  # Orbit planning
        log(maya_id, nova, "issue_transition", TUE, "09:30", key="NOVA-2", status_to="In Progress"),
        log(maya_id, nova, "issue_transition", TUE, "12:00", key="NOVA-2", status_from="In Progress", status_to="Review"),
        *(log(maya_id, nova, "commit", TUE, t) for t in ("10:15", "11:00", "11:45", "12:40", "13:20")),
        # Unmatched evidence never becomes a suggestion: its time stays Unassigned.
        log(maya_id, None, "commit", TUE, "16:45", match_status="ambiguous"),
    ])
    db.commit()
    db.close()
    headers = _auth(_login(client, "maya.fernando@surge.global")["access_token"])
    return client, headers, ids


def maya_db(test_env):
    db = test_env[1]()
    return db, db.query(User).filter_by(email="maya.fernando@surge.global").one().id


def open_week(client, headers, week=WEEK):
    resp = client.get("/api/timesheets/me", params={"week_start": week.isoformat()}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def day_of(sheet, day):
    return next(d for d in sheet["days"] if d["day"] == day.isoformat())


def lines_on(sheet, day):
    return [ln for g in sheet["groups"] for ln in g["lines"] if ln["day"] == day.isoformat()]


def add_line(client, headers, sheet, day, hours, *, project_id=None, type_="admin"):
    return client.post(f"/api/timesheets/{sheet['id']}/lines", headers=headers, json={
        "project_id": project_id, "type": type_, "day": day.isoformat(), "hours": hours,
    })


def test_golden_tuesday_and_idempotent_open(maya):
    client, headers, ids = maya
    sheet = open_week(client, headers)
    assert sheet["status"] == "draft"
    assert [g["name"] for g in sheet["groups"]] == ["Nova", "Internal"]  # declined Orbit meeting: nothing
    tue = [(ln["source"], ln["type"], ln["hours"], ln["flags"]) for ln in lines_on(sheet, TUE)]
    assert sorted(tue) == sorted([
        ("calendar", "client meeting", 1.5, []),
        ("jira", "development", 2.5, []),
        ("github", "development", 1.25, ["estimate"]),
    ])
    assert day_of(sheet, TUE) == {"day": TUE.isoformat(), "cap_hours": 6.0, "total_hours": 5.25,
                                  "unassigned_hours": 0.75, "overtime_hours": 0.0}
    assert day_of(sheet, WEEK)["cap_hours"] == 0  # Saturday
    assert "detail" not in str(sheet) and "private title" not in str(sheet)

    again = open_week(client, headers)
    assert again["id"] == sheet["id"]
    assert {ln["id"] for ln in lines_on(again, TUE)} == {ln["id"] for ln in lines_on(sheet, TUE)}


def test_reopen_keeps_answers_and_follows_new_evidence(test_env, maya):
    client, headers, ids = maya
    nova = ids["TECH-NOVA"]
    sheet = open_week(client, headers)
    jira = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "jira")
    resp = client.patch(f"/api/timesheets/lines/{jira['id']}", headers=headers, json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text

    db, maya_id = maya_db(test_env)
    late = log(maya_id, None, "commit", THU, "10:00", match_status="needs_project")
    db.add_all([log(maya_id, nova, "commit", WED, "10:00"), late])
    db.commit()

    again = open_week(client, headers)
    assert len(lines_on(again, TUE)) == 3
    (same,) = [ln for ln in lines_on(again, TUE) if ln["id"] == jira["id"]]
    assert (same["status"], same["hours"]) == ("confirmed", 2.5)
    assert [(ln["source"], ln["hours"]) for ln in lines_on(again, WED)] == [("github", 0.5)]
    assert lines_on(again, THU) == []  # needs_project evidence stays out until it has a project

    late.project_id, late.match_status = nova, "matched"
    db.commit()
    db.close()
    assert [ln["source"] for ln in lines_on(open_week(client, headers), THU)] == ["github"]


def test_hand_back_rows_reach_the_builder_with_their_role(test_env, maya):
    # Thursday, SCRUM-4 assigned to Maya; Daniel's hand-back (14:45) and Done (17:00) are her assignee rows.
    client, headers, ids = maya
    db, maya_id = maya_db(test_env)
    nova = ids["TECH-NOVA"]
    db.add_all([
        log(maya_id, nova, "issue_transition", THU, t, key="SCRUM-4", status_from=f, status_to=to, role=role)
        for t, f, to, role in [("10:00", "To Do", "In Progress", "both"), ("12:00", "In Progress", "In Review", "both"),
                               ("14:45", "In Review", "In Progress", "assignee"), ("16:30", "In Progress", "In Review", "both"),
                               ("17:00", "In Review", "Done", "assignee")]
    ])
    db.commit()
    db.close()
    assert [(ln["source"], ln["hours"]) for ln in lines_on(open_week(client, headers), THU)] == [("jira", 2.0), ("jira", 1.75)]


def test_confirmed_session_relabelled_github_is_not_suggested_again(test_env, maya):
    client, headers, ids = maya
    db, maya_id = maya_db(test_env)
    db.add(log(maya_id, ids["TECH-NOVA"], "issue_transition", THU, "10:00", key="NOVA-4", status_to="Done"))
    db.commit()
    (point,) = lines_on(open_week(client, headers), THU)
    assert (point["source"], point["hours"]) == ("jira", 0.5)
    resp = client.patch(f"/api/timesheets/lines/{point['id']}", headers=headers, json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text
    # A commit joins the same session, which is now labelled github: already answered, no second line.
    db.add(log(maya_id, ids["TECH-NOVA"], "commit", THU, "10:10"))
    db.commit()
    db.close()
    assert [(ln["id"], ln["status"]) for ln in lines_on(open_week(client, headers), THU)] == [(point["id"], "confirmed")]


def test_confirmed_session_does_not_hide_a_later_block_over_its_commit(test_env, maya):
    client, headers, ids = maya
    nova = ids["TECH-NOVA"]
    db, maya_id = maya_db(test_env)
    transitions = [
        log(maya_id, None, "issue_transition", MON, "09:00", key="NOVA-5", status_to="In Progress",
            match_status="needs_project"),
        log(maya_id, None, "issue_transition", MON, "12:00", key="NOVA-5", status_from="In Progress",
            status_to="Review", match_status="needs_project"),
    ]
    db.add_all([log(maya_id, nova, "commit", MON, "10:40"), *transitions])
    db.commit()
    (session,) = lines_on(open_week(client, headers), MON)
    assert (session["source"], session["hours"]) == ("github", 0.5)
    resp = client.patch(f"/api/timesheets/lines/{session['id']}", headers=headers, json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text

    for t in transitions:
        t.project_id, t.match_status = nova, "matched"
    db.commit()
    db.close()
    mon = sorted((ln["source"], ln["status"], ln["hours"]) for ln in lines_on(open_week(client, headers), MON))
    assert mon == [("github", "confirmed", 0.5), ("jira", "suggested", 3.0)]


def test_confirmed_jira_line_keeps_the_meeting_inside_its_window(test_env, maya):
    client, headers, ids = maya
    nova = ids["TECH-NOVA"]
    db, maya_id = maya_db(test_env)
    db.add_all([
        log(maya_id, nova, "issue_transition", WED, "09:00", key="NOVA-3", status_to="In Progress"),
        log(maya_id, nova, "issue_transition", WED, "12:00", key="NOVA-3", status_from="In Progress", status_to="Review"),
        log(maya_id, nova, "meeting", WED, "10:00", end="11:00", response="accepted"),
    ])
    db.commit()
    db.close()

    sheet = open_week(client, headers)
    wed = {ln["source"]: ln for ln in lines_on(sheet, WED)}
    assert (wed["calendar"]["hours"], wed["calendar"]["flags"]) == (1.0, [])
    assert (wed["jira"]["hours"], wed["jira"]["flags"]) == (2.0, ["overlap"])  # its evidence lists the meeting
    resp = client.patch(f"/api/timesheets/lines/{wed['jira']['id']}", headers=headers, json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text

    again = {ln["source"]: ln for ln in lines_on(open_week(client, headers), WED)}
    assert again["jira"]["status"] == "confirmed"
    meeting = again["calendar"]
    assert (meeting["id"], meeting["status"], meeting["hours"], meeting["flags"]) == (
        wed["calendar"]["id"], "suggested", 1.0, [])


def test_concurrent_first_open_uses_the_existing_sheet(maya, monkeypatch):
    client, headers, _ = maya
    first = open_week(client, headers)
    real, calls = timesheet_repo.get_for_week, count()
    # The second request misses the sheet once, as if the other request had not committed yet.
    monkeypatch.setattr(timesheet_repo, "get_for_week",
                        lambda db, **kw: None if next(calls) == 0 else real(db, **kw))
    assert open_week(client, headers)["id"] == first["id"]


def test_suggestions_off_leaves_the_week_empty(maya):
    client, headers, _ = maya
    resp = client.put("/api/auth/me/privacy", headers=headers, json={"timesheet_suggestions_enabled": False})
    assert resp.status_code == 200, resp.text
    sheet = open_week(client, headers)
    assert all(g["lines"] == [] for g in sheet["groups"])
    assert day_of(sheet, TUE)["unassigned_hours"] == 6.0


def test_future_evidence_waits_until_it_happens(test_env, maya):
    client, headers, ids = maya
    day = business_today() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    db, maya_id = maya_db(test_env)
    db.add(log(maya_id, ids["TECH-NOVA"], "meeting", day, "10:00", end="11:00", response="accepted"))
    db.commit()
    db.close()
    sheet = open_week(client, headers, day - timedelta(days=(day.weekday() - 5) % 7))
    assert lines_on(sheet, day) == []


def test_tc20_manual_lines(maya):
    client, headers, ids = maya
    sheet = open_week(client, headers)

    resp = add_line(client, headers, sheet, WED, 2, project_id=ids["TECH-NOVA"], type_="knowledge transfer")
    assert resp.status_code == 201, resp.text
    (line,) = lines_on(resp.json(), WED)
    assert (line["source"], line["status"], line["hours"]) == ("manual", "confirmed", 2.0)

    over = add_line(client, headers, sheet, THU, 7, type_="training")
    assert over.status_code == 422 and "cap" in over.json()["detail"]
    over_day = add_line(client, headers, sheet, TUE, 1)  # 5.25 + 1 > 6
    assert over_day.status_code == 422

    lumen = add_line(client, headers, sheet, WED, 1, project_id=ids["DES-LUMEN"], type_="research")
    assert lumen.status_code == 422 and "not a member" in lumen.json()["detail"]
    assert len(lines_on(open_week(client, headers), WED)) == 1


def test_tc21_submit_validation_and_read_only(test_env, maya):
    client, headers, _ = maya
    sheet = open_week(client, headers)
    for day, hours in ((MON, 6), (WED, 6), (THU, 6), (FRI, 6)):
        assert add_line(client, headers, sheet, day, hours).status_code == 201

    refused = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json={})
    assert refused.status_code == 422
    assert refused.json()["detail"]["days"] == [{"day": TUE.isoformat(), "flags": ["unassigned"]}]

    # Maya places the 0.75h on Nova development by editing the Jira line.
    jira = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "jira")
    resp = client.patch(f"/api/timesheets/lines/{jira['id']}", headers=headers, json={"hours": 3.25})
    assert resp.status_code == 200, resp.text
    edited = next(ln for ln in lines_on(resp.json(), TUE) if ln["id"] == jira["id"])
    assert (edited["status"], edited["hours"], edited["was_hours"]) == ("edited", 3.25, 2.5)

    ok = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json={})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "submitted" and ok.json()["submitted_at"]

    assert client.patch(f"/api/timesheets/lines/{jira['id']}", headers=headers,
                        json={"status": "removed"}).status_code == 409
    assert add_line(client, headers, sheet, TUE, 0.25).status_code == 409
    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json={}).status_code == 409

    db = test_env[1]()
    events = [e for (e,) in db.query(SecurityAuditLog.event_type).filter(SecurityAuditLog.event_type.like("timesheet.%"))]
    db.close()
    assert sorted(events) == ["timesheet.line_added"] * 4 + ["timesheet.line_edited", "timesheet.submitted"]


def test_unanswered_meeting_blocks_submit_even_when_acknowledged(test_env, maya):
    client, headers, ids = maya
    _, SessionLocal = test_env
    db = SessionLocal()
    maya_id = db.query(User).filter_by(email="maya.fernando@surge.global").one().id
    db.add(log(maya_id, ids["TECH-NOVA"], "meeting", MON, "10:00", end="11:00", response="tentative"))
    db.commit()
    db.close()

    sheet = open_week(client, headers)
    (question,) = lines_on(sheet, MON)
    assert (question["hours"], question["flags"], question["status"]) == (1.0, ["did_you_attend"], "suggested")

    ack = {"acknowledge_under_cap": True}
    refused = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json=ack)
    assert refused.status_code == 422
    assert refused.json()["detail"]["days"] == [{"day": MON.isoformat(), "flags": ["unanswered_meeting"]}]

    resp = client.patch(f"/api/timesheets/lines/{question['id']}", headers=headers, json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text
    (answered,) = lines_on(resp.json(), MON)
    assert (answered["status"], answered["hours"]) == ("confirmed", 1.0)
    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json=ack).status_code == 200


def test_unanswered_meeting_counts_only_after_yes(test_env, maya):
    """US16-03: a 'did you attend?' line adds no hours (total, Unassigned, cap) until answered yes."""
    client, headers, ids = maya
    db = test_env[1]()
    maya_id = db.query(User).filter_by(email="maya.fernando@surge.global").one().id
    db.add(log(maya_id, ids["TECH-NOVA"], "meeting", MON, "10:00", end="11:00", response="tentative"))
    db.commit()
    db.close()

    sheet = open_week(client, headers)
    (question,) = lines_on(sheet, MON)
    assert (day_of(sheet, MON)["total_hours"], day_of(sheet, MON)["unassigned_hours"]) == (0.0, 6.0)
    assert add_line(client, headers, sheet, MON, 6).status_code == 201  # the unanswered hour does not use the cap

    over = client.patch(f"/api/timesheets/lines/{question['id']}", headers=headers, json={"status": "confirmed"})
    assert over.status_code == 422 and "over its 6h cap" in over.text  # yes would make the day 7h

    resp = client.patch(f"/api/timesheets/lines/{question['id']}", headers=headers, json={"status": "removed"})
    assert resp.status_code == 200 and day_of(resp.json(), MON)["total_hours"] == 6.0


def test_returned_sheet_accepts_edits_and_resubmit(test_env, maya):
    client, headers, _ = maya
    sheet = open_week(client, headers)
    db = test_env[1]()
    db.get(Timesheet, sheet["id"]).status = "returned"
    db.commit()
    db.close()

    jira = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "jira")
    resp = client.patch(f"/api/timesheets/lines/{jira['id']}", headers=headers, json={"hours": 3.25})
    assert resp.status_code == 200, resp.text
    ok = client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers, json={"acknowledge_under_cap": True})
    assert ok.status_code == 200 and ok.json()["status"] == "submitted"


def test_line_edit_cap_and_restore_rules(test_env, maya):
    client, headers, _ = maya
    sheet = open_week(client, headers)
    github = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "github")  # 1.25h
    (manual,) = lines_on(add_line(client, headers, sheet, WED, 1).json(), WED)

    def patch(line, body):
        return client.patch(f"/api/timesheets/lines/{line['id']}", headers=headers, json=body)

    # A day already over its cap (6.75h of 6h) still lets hours come down.
    db = test_env[1]()
    db.query(TimesheetLine).filter_by(id=manual["id"]).one().hours = 6.75
    db.commit()
    db.close()
    assert patch(manual, {"hours": 6.5}).status_code == 200
    assert patch(manual, {"hours": 6.75}).status_code == 422

    assert patch(github, {"status": "removed"}).status_code == 200  # Tuesday 4.0h
    refused = patch(github, {"hours": 0.5})
    assert refused.status_code == 422 and refused.json()["detail"] == "Restore the line first."
    assert patch(manual, {"hours": 1}).status_code == 200
    assert add_line(client, headers, sheet, TUE, 1.5).status_code == 201  # Tuesday 5.5h
    assert patch(github, {"status": "confirmed"}).status_code == 422  # restoring 1.25h would make 6.75h
    restored = patch(github, {"status": "confirmed", "hours": 0.5})
    assert restored.status_code == 200, restored.text
    line = next(ln for ln in lines_on(restored.json(), TUE) if ln["id"] == github["id"])
    assert (line["status"], line["hours"], line["was_hours"]) == ("edited", 0.5, 1.25)


def test_validation_and_ownership(maya):
    client, headers, _ = maya
    sheet = open_week(client, headers)

    bad_week = client.get("/api/timesheets/me", params={"week_start": MON.isoformat()}, headers=headers)
    assert bad_week.status_code == 422

    assert add_line(client, headers, sheet, WED, 0.3).status_code == 422
    assert add_line(client, headers, sheet, WED + timedelta(days=7), 1).status_code == 422  # not this week

    tomorrow = business_today() + timedelta(days=1)
    future_week = tomorrow - timedelta(days=(tomorrow.weekday() - 5) % 7)
    future = add_line(client, headers, open_week(client, headers, future_week), tomorrow, 1)
    next_sheet = open_week(client, headers, WEEK + timedelta(days=7 * 520))
    early = client.post(f"/api/timesheets/{next_sheet['id']}/submit", headers=headers, json={"acknowledge_under_cap": True})
    assert early.status_code == 422 and "not started" in early.json()["detail"]
    assert add_line(client, headers, sheet, WED, 1, project_id="").status_code == 422  # not a phantom project
    assert future.status_code == 422 and "Future" in future.json()["detail"]

    # Liam cannot see or touch Maya's sheet or lines: they look missing.
    liam = _auth(_login(client, "liam.perera@surge.global")["access_token"])
    line_id = lines_on(sheet, TUE)[0]["id"]
    assert add_line(client, liam, sheet, WED, 1).status_code == 404
    assert client.patch(f"/api/timesheets/lines/{line_id}", headers=liam, json={"status": "removed"}).status_code == 404
    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=liam, json={}).status_code == 404
    assert open_week(client, liam)["id"] != sheet["id"]


def test_evidence_without_hours_is_explained(test_env, maya):
    client, headers, ids = maya
    db, maya_id = maya_db(test_env)
    short = [log(maya_id, ids["TECH-NOVA"], "issue_transition", WED, "14:00", key="NOVA-9", status_to="In Progress"),
             log(maya_id, ids["TECH-NOVA"], "issue_transition", WED, "14:02", key="NOVA-9",
                 status_from="In Progress", status_to="In Review")]
    db.add_all(short)
    db.commit()
    short_ids = {e.id for e in short}

    sheet = open_week(client, headers)
    assert {i: r for i, r in sheet["evidence_notes"].items() if i in short_ids} == dict.fromkeys(short_ids, "too_short")
    on_lines = {i for g in sheet["groups"] for ln in g["lines"] for i in ln["evidence_ids"]}
    assert on_lines and not on_lines & set(sheet["evidence_notes"])  # counted evidence needs no excuse
    assert "not_attending" in sheet["evidence_notes"].values()  # the declined Orbit planning

    # Work inside a line the employee already confirmed: covered, once the page is opened again.
    block = next(ln for ln in lines_on(sheet, TUE) if ln["source"] == "jira")
    commit = log(maya_id, ids["TECH-NOVA"], "commit", TUE, "10:30")
    db.add(commit)
    db.commit()
    confirmed = client.patch(f"/api/timesheets/lines/{block['id']}", headers=headers, json={"status": "confirmed"}).json()
    assert commit.id not in confirmed["evidence_notes"]
    sheet = open_week(client, headers)
    assert sheet["evidence_notes"][commit.id] == "covered"
    before = [(ln["id"], ln["hours"]) for g in sheet["groups"] for ln in g["lines"]]

    assert client.post(f"/api/timesheets/{sheet['id']}/submit", headers=headers,
                       json={"acknowledge_under_cap": True}).status_code == 200
    late = log(maya_id, ids["TECH-NOVA"], "commit", THU, "10:00")
    db.add(late)
    db.commit()
    locked = open_week(client, headers)
    assert locked["evidence_notes"][late.id] == "locked"
    assert [(ln["id"], ln["hours"]) for g in locked["groups"] for ln in g["lines"]] == before  # explained, not changed
    db.close()


@pytest.mark.parametrize("answer,left", [
    ({"status": "confirmed"}, ("confirmed", 6)), ({"hours": 3}, ("edited", 3)), ({"status": "removed"}, ("removed", 6)),
])
def test_answering_one_day_of_a_jira_block_keeps_the_other_days(test_env, maya, answer, left):
    client, headers, ids = maya
    db, maya_id = maya_db(test_env)
    nova = ids["TECH-NOVA"]
    db.add_all([
        log(maya_id, nova, "issue_transition", WED, "09:00", key="NOVA-9", status_to="In Progress"),
        log(maya_id, nova, "issue_transition", FRI, "17:00", key="NOVA-9", status_from="In Progress", status_to="Done"),
    ])
    db.commit()
    db.close()
    sheet = open_week(client, headers)
    (wednesday,), thursday, friday = (lines_on(sheet, d) for d in (WED, THU, FRI))
    assert len(thursday) == len(friday) == 1 and wednesday["hours"] == 6
    resp = client.patch(f"/api/timesheets/lines/{wednesday['id']}", headers=headers, json=answer)
    assert resp.status_code == 200, resp.text
    for _ in range(2):
        sheet = open_week(client, headers)
        assert [(ln["id"], ln["status"], ln["hours"]) for ln in lines_on(sheet, WED)] == [(wednesday["id"], *left)]
        assert (lines_on(sheet, THU), lines_on(sheet, FRI)) == (thursday, friday)


def test_confirmed_meeting_whose_day_changes_is_not_suggested_twice(test_env, maya):
    client, headers, ids = maya
    db, maya_id = maya_db(test_env)
    meeting = log(maya_id, ids["TECH-NOVA"], "meeting", WED, "10:00", end="11:00", response="accepted")
    db.add(meeting)
    db.commit()
    (line,) = lines_on(open_week(client, headers), WED)
    assert client.patch(f"/api/timesheets/lines/{line['id']}", headers=headers, json={"status": "confirmed"}).status_code == 200
    meeting.occurred_at, meeting.ends_at = at(THU, "10:00"), at(THU, "11:00")
    db.commit()
    db.close()
    sheet = open_week(client, headers)
    assert [ln["id"] for ln in lines_on(sheet, WED)] == [line["id"]] and lines_on(sheet, THU) == []
