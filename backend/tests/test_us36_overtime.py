"""US36 overtime: a manual line with a reason, outside the normal day limit and within 12h a day."""

import pytest
from test_timesheets import FRI, MON, THU, TUE, WED, WEEK, day_of, lines_on
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, DANIEL, MAYA, SARAH, env,
)
from test_us07_leave_in_timesheet import approvals, changed_days, evidence, holiday, sheet_of, submit, take

from app.modules.identity.models import EmploymentType, SecurityAuditLog, User
from app.modules.projects.repository import project_repo
from app.modules.timesheets.models import TimesheetLine

WHY = "Release night for the client"


def add(env, sheet, day, hours, who=DANIEL, *, overtime=False, project=None, **body):
    if overtime:
        body = {"note": WHY, "overtime": True, **body}
    return env.client.post(f"/api/timesheets/{sheet['id']}/lines", headers=env.h(who), json={
        "project_id": project and project_repo.get_by_code(env.db, project).id, "type": "development",
        "day": day.isoformat(), "hours": hours, **body})


def added(*args, **kw):
    resp = add(*args, **kw)
    assert resp.status_code == 201, resp.text
    return resp.json()


def refused(resp, words):
    assert resp.status_code == 422 and words in resp.json()["detail"], resp.text


def patch(env, line, who=DANIEL, **body):
    return env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(who), json=body)


def overtime_lines(sheet):
    return [ln for g in sheet["groups"] for ln in g["lines"] if ln["overtime"]]


def set_employment(env, who, kind):
    env.db.query(User).filter_by(id=env.uid(who)).update({"employment_type": kind.value})
    env.db.commit()


# ---------- Day limits ----------


def test_us36_weekend_line_is_shown_apart_from_normal_hours(env):
    sheet = sheet_of(env, DANIEL)
    refused(add(env, sheet, WEEK, 3), "over its 0h cap")  # without overtime a Saturday still has no hours
    added(env, sheet, MON, 6)
    sheet = added(env, sheet, WEEK, 3, overtime=True, note=f"  {WHY} ")
    (line,) = lines_on(sheet, WEEK)
    assert (line["overtime"], line["flags"], line["source"], line["status"], line["note"]) == (
        True, ["overtime"], "manual", "confirmed", WHY)
    assert day_of(sheet, WEEK) == {"day": str(WEEK), "cap_hours": 0.0, "total_hours": 0.0, "unassigned_hours": 0.0,
                                   "overtime_hours": 3.0}
    assert (sheet["normal_hours"], sheet["overtime_hours"]) == (6, 3)
    assert [ln["overtime"] for ln in lines_on(sheet, MON)] == [False]


@pytest.mark.parametrize("note", ["", "  ", " ab ", "x" * 501, None])
def test_us36_a_line_without_a_proper_reason_is_refused(env, note):
    sheet = sheet_of(env, DANIEL)
    assert add(env, sheet, WEEK, 1, overtime=True, note=note).status_code == 422
    assert env.db.query(TimesheetLine).count() == 0


def test_us36_reason_length_is_counted_after_trimming(env):
    sheet = sheet_of(env, DANIEL)
    for note in ("abc", f"  {'x' * 500}  "):
        assert overtime_lines(added(env, sheet, WEEK, 1, overtime=True, note=note))[-1]["overtime"]
    assert add(env, sheet, MON, 1).status_code == 201  # a normal line still needs no note


def test_us36_eight_plus_four_fits_and_a_quarter_more_does_not(env):
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 8)
    refused(add(env, sheet, MON, 4.25, overtime=True), "12.25h with overtime, over the 12h limit for one day.")
    sheet = added(env, sheet, MON, 4, overtime=True)
    assert (day_of(sheet, MON)["total_hours"], day_of(sheet, MON)["overtime_hours"]) == (8, 4)
    refused(add(env, sheet, MON, 0.25), "would total 8.25h, over its 8h cap.")  # the normal limit is unchanged
    refused(add(env, sheet, MON, 0.25, overtime=True), "12.25h")
    refused(add(env, sheet, WEEK, 12.25, overtime=True), "12.25h")
    assert add(env, sheet, WEEK, 12, overtime=True).status_code == 201


def test_us36_overtime_first_limits_the_normal_hours_added_later(env):
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 5, overtime=True)
    refused(add(env, sheet, MON, 7.25), "12.25h with overtime")
    sheet = added(env, sheet, MON, 7)
    (normal,) = [ln for ln in lines_on(sheet, MON) if not ln["overtime"]]
    refused(patch(env, normal, hours=8), "13h with overtime")


def test_us36_without_overtime_only_the_normal_limit_applies(env):
    env.db.query(User).filter_by(id=env.uid(DANIEL)).update({"weekly_capacity_hours": 70})
    env.db.commit()
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 14)
    refused(add(env, sheet, MON, 0.25, overtime=True), "14.25h with overtime")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200


def test_us36_same_checks_as_any_manual_line(env):
    sheet = sheet_of(env, DANIEL)
    refused(add(env, sheet, WEEK, 1.1, overtime=True), "0.25h steps")
    refused(add(env, sheet, WEEK, 1, overtime=True, project="TECH-NOVA"), "not a member")
    assert add(env, sheet, WEEK, 1, who=ALEX, overtime=True).status_code == 404


# ---------- Editing ----------


def test_us36_editing_keeps_the_reason_the_type_and_the_limit(env):
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 8)
    (line,) = overtime_lines(added(env, sheet, MON, 2, overtime=True))
    for note in ("", "   ", "ab"):
        refused(patch(env, line, note=note), "reason")
    refused(patch(env, line, hours=4.25), "12.25h")
    (after,) = overtime_lines(patch(env, line, hours=4, note=" Longer release ", overtime=False, flags=[]).json())
    assert (after["hours"], after["note"], after["flags"], after["was_hours"]) == (4, "Longer release", ["overtime"], None)

    gone = patch(env, line, status="removed").json()
    assert gone["overtime_hours"] == day_of(gone, MON)["overtime_hours"] == 0
    added(env, sheet, MON, 1, overtime=True)
    refused(patch(env, line, status="confirmed"), "13h")  # restoring is checked like adding
    back = patch(env, line, status="confirmed", hours=3).json()
    assert back["overtime_hours"] == 4 and all(ln["flags"] == ["overtime"] for ln in overtime_lines(back))


# ---------- Leave and holidays ----------


def test_us36_holiday_allows_overtime_and_full_day_leave_does_not(env):
    holiday(env, TUE)
    take(env, DANIEL, WED)
    take(env, DANIEL, THU, part="morning")
    take(env, DANIEL, THU, part="afternoon", code="unpaid")
    sheet = sheet_of(env, DANIEL)
    refused(add(env, sheet, TUE, 1), "over its 0h cap")
    refused(add(env, sheet, TUE, 12.25, overtime=True), "12.25h")
    added(env, sheet, TUE, 12, overtime=True)
    for day in (WED, THU):  # two half days are a whole day too
        refused(add(env, sheet, day, 0.25, overtime=True), "full day of approved leave")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200


def test_us36_part_day_leave_uses_up_part_of_the_twelve_hours(env):
    take(env, DANIEL, WED, part="morning")
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, WED, 4)
    refused(add(env, sheet, WED, 4.25, overtime=True), "8.25h with overtime, over the 8h limit for one day after leave")
    added(env, sheet, WED, 4, overtime=True)
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200


def test_us36_leave_approved_after_the_line_is_caught_on_submission(env):
    sheet = sheet_of(env, DANIEL)
    (on_wed,) = overtime_lines(added(env, sheet, WED, 2, overtime=True))
    added(env, sheet, THU, 4)
    sheet = added(env, sheet, THU, 5, overtime=True)
    (on_thu,) = [ln for ln in overtime_lines(sheet) if ln["day"] == str(THU)]
    take(env, DANIEL, WED)
    take(env, DANIEL, THU, part="morning")

    resp = submit(env, sheet, DANIEL, acknowledge_under_cap=True)
    assert changed_days(resp) == [{"day": str(WED), "flags": ["overtime_on_leave"]},
                                  {"day": str(THU), "flags": ["over_total"]}]
    assert "Remove the overtime" in resp.json()["detail"]["message"] and "within 12h" in resp.json()["detail"]["message"]
    assert len(overtime_lines(sheet_of(env, DANIEL))) == 2  # nothing is deleted for them
    assert patch(env, on_thu, hours=4).status_code == 200  # 4h normal + 4h overtime + 4h leave = 12h
    assert patch(env, on_wed, status="removed").status_code == 200
    refused(patch(env, on_wed, status="confirmed"), "full day of approved leave")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200


def test_us36_suggestions_arriving_later_are_caught_and_never_overtime(env):
    set_employment(env, MAYA, EmploymentType.PART_TIME)  # Maya has the evidence and 6h days
    sheet = sheet_of(env)
    added(env, sheet, WED, 8, MAYA, overtime=True)
    evidence(env, (("meeting", WED, "09:00"), {"end": "14:30", "response": "accepted"}),
             (("commit", WEEK, "10:00"), {}), (("commit", WED, "22:00"), {}))
    sheet = sheet_of(env)
    assert lines_on(sheet, WEEK) == [] and "weekend" in sheet["evidence_notes"].values()
    assert [(ln["source"], ln["hours"]) for ln in overtime_lines(sheet)] == [("manual", 8)]
    assert day_of(sheet, WED)["overtime_hours"] == 8 and day_of(sheet, WED)["total_hours"] > 4
    resp = submit(env, sheet, acknowledge_under_cap=True)
    assert changed_days(resp) == [{"day": str(WED), "flags": ["over_total"]}]


# ---------- Interns ----------


def test_us36_interns_are_refused_and_keep_older_lines(env):
    sheet = sheet_of(env)
    resp = add(env, sheet, WEEK, 1, MAYA, overtime=True)
    assert (resp.status_code, resp.json()["detail"]) == (403, "Interns cannot record overtime.")
    assert env.db.query(SecurityAuditLog).filter_by(event_type="rbac.denied").count() == 1
    assert add(env, sheet, MON, 1, MAYA).status_code == 201

    sheet = sheet_of(env, DANIEL)
    (line,) = overtime_lines(added(env, sheet, WEEK, 3, overtime=True))
    set_employment(env, DANIEL, EmploymentType.INTERN)
    assert patch(env, line, hours=4).status_code == 403
    assert patch(env, line, status="removed").status_code == 200
    assert patch(env, line, status="confirmed").status_code == 403  # restoring is adding
    set_employment(env, DANIEL, EmploymentType.FULL_TIME)
    assert patch(env, line, status="confirmed").status_code == 200
    set_employment(env, DANIEL, EmploymentType.INTERN)
    assert patch(env, line, hours=2, note="Shorter than planned").status_code == 200
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200
    assert sheet_of(env, DANIEL)["overtime_hours"] == 2


# ---------- Approval, plan and audit ----------


def test_us36_overtime_only_week_takes_both_steps_and_survives_a_return(env):
    env.join("TECH-NOVA", DANIEL)
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, WEEK, 3, overtime=True, project="TECH-NOVA")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200
    assert approvals(env, SARAH) == []  # the project manager first

    (item,) = approvals(env, ALEX)
    (group,) = item["groups"]
    assert (item["stage"], group["name"], group["normal_hours"], group["overtime_hours"]) == ("project", "Nova", 0, 3)
    assert group["lines"] == [{"day": str(WEEK), "type": "development", "hours": 3.0, "source_label": "manual",
                               "note": WHY, "flags": ["overtime"], "overtime": True}]
    decide = lambda who, item, action, **body: env.client.post(
        f"/api/timesheets/approvals/{item['id']}/{action}", headers=env.h(who), json=body)
    assert decide(ALEX, item, "return", reason="Which release?").status_code == 200

    sheet = sheet_of(env, DANIEL)
    assert (sheet["status"], sheet["overtime_hours"], len(overtime_lines(sheet))) == ("returned", 3, 1)
    added(env, sheet, MON, 2, project="TECH-NOVA")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200
    (again,) = approvals(env, ALEX)
    assert decide(ALEX, again, "approve").json()["timesheet_status"] == "pm_approved"
    (final,) = approvals(env, SARAH)
    assert [(g["normal_hours"], g["overtime_hours"]) for g in final["groups"]] == [(2, 3)]
    assert decide(SARAH, final, "approve").json()["timesheet_status"] == "approved"
    assert sheet_of(env, DANIEL)["overtime_hours"] == 3


def test_us36_overtime_without_a_project_has_only_the_final_step(env):
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, WEEK, 3, overtime=True)
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200
    assert approvals(env, ALEX) == []
    (final,) = approvals(env, SARAH)
    assert (final["stage"], final["groups"][0]["overtime_hours"]) == ("final", 3)


def test_us36_overtime_counts_as_actual_hours_against_the_plan(env):
    env.join("TECH-NOVA", DANIEL, planned=8, week=WEEK)
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 8, project="TECH-NOVA")
    sheet = added(env, sheet, WEEK, 5, overtime=True, project="TECH-NOVA")
    (plan,) = sheet["allocations"]
    assert (plan["allocated_hours"], plan["actual_hours"]) == (8, 13)
    resp = submit(env, sheet, DANIEL, acknowledge_under_cap=True)
    assert resp.status_code == 422 and [p["actual"] for p in resp.json()["detail"]["projects"]] == [13]
    reasons = {plan["project_id"]: "Release moved forward"}
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True, variance_reasons=reasons).status_code == 200


def test_us36_the_audit_names_overtime_but_not_the_reason(env):
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, FRI, 1)
    added(env, sheet, WEEK, 3, overtime=True)
    rows = env.db.query(SecurityAuditLog).filter_by(event_type="timesheet.line_added").all()
    assert sorted(r.detail for r in rows) == [
        f"Added 1h of development on {FRI} to Internal", f"Added 3h of development overtime on {WEEK} to Internal"]
    assert sorted("overtime" in r.metadata_json for r in rows) == [False, True]
    assert not any(WHY in str((r.detail, r.metadata_json)) for r in env.db.query(SecurityAuditLog))
