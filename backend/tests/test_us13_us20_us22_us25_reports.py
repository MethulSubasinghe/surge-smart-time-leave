"""US13 team capacity, US20 planned versus actual, US22 export, US25 utilisation."""

import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import event
from test_timesheets import FRI, MON, THU, TUE, WED, WEEK
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, AMARA, DANIEL, ELENA, MAYA, NADIA, SARAH, SECRET, env,
)
from test_us07_leave_in_timesheet import approvals, holiday, sheet_of, submit, take
from test_us36_overtime import WHY, added

from app.modules.identity.contracts import EmployeeDTO
from app.modules.identity.models import AccountRequest, Department, SecurityAuditLog, User, UserPrivacySetting
from app.modules.leave.contracts import TimeOff
from app.modules.leave.models import LeaveRequest, LeaveType
from app.modules.projects.models import Project, ProjectAllocation, ProjectMembership
from app.modules.reports.calculation import capacity_days, csv_cell, utilisation_percent
from app.modules.reports.service import MAX_DAYS
from app.modules.timesheets.models import Timesheet, TimesheetLine

NINA, MARCUS, CLAIRE = "nina.kaur@surge.global", "it.manager@surge.global", "design.manager@surge.global"
TARA = "tara.sen@surge.global"
WHOLE = {"start": str(WEEK), "end": str(FRI)}
LEAVE_WORDS = ("Annual", "annual", "Unpaid leave", SECRET, WHY)  # none of these may leave the HR export


def get(env, who, report, status=200, **params):
    resp = env.client.get(f"/api/reports/{report}", headers=env.h(who), params={**WHOLE, **params})
    assert resp.status_code == status, resp.text
    return resp


def project(env, code="TECH-NOVA"):
    return env.db.query(Project).filter_by(code=code).one()


def rows_of(report):
    return {(r["user_name"], r["week_start"]): r for r in report["rows"]}


def table(resp):
    """(the lines above the header, the data rows by column name)"""
    lines = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    header = lines.index([])
    return dict(lines[:header]), [dict(zip(lines[header + 1], ln)) for ln in lines[header + 2:]]


def audits(env, event_type):
    env.db.expire_all()
    return env.db.query(SecurityAuditLog).filter_by(event_type=event_type).all()


def add_sheet(env, who, status, *lines, week=WEEK):
    """lines: (day, hours, project code or None[, type, flags])"""
    sheet = Timesheet(user_id=env.uid(who), week_start=week, status=status)
    env.db.add(sheet)
    env.db.flush()
    for day, hours, code, kind, flags in ((*ln, "development", [])[:5] for ln in lines):
        env.db.add(TimesheetLine(
            timesheet_id=sheet.id, day=day, project_id=project(env, code).id if code else None, type=kind,
            hours=Decimal(str(hours)), source="manual", status="confirmed", note=SECRET, flags=flags))
    env.db.commit()
    return sheet


def edit(env, who, **values):
    env.db.query(User).filter_by(id=env.uid(who)).update(values)
    env.db.commit()


def decide_all(env, who):
    for item in approvals(env, who):
        resp = env.client.post(f"/api/timesheets/approvals/{item['id']}/approve", headers=env.h(who))
        assert resp.status_code == 200, resp.text


# ---------- One small example, calculated by hand ----------

"""
Technology, Saturday 12 to Friday 18 December 2026. Thursday is a public holiday. Hours:

            scheduled  holiday  leave                    available  pending leave
  Sarah        40         8       0                         32       8 (Wed, waits for Leadership)
  Alex         40         8       0                         32       0
  Daniel       40         8      16 (Wed, Fri)              16       0   Wed to Fri asked; Thu is the holiday
  Maya         30         6       6 (Fri)                   18       0   6h a day
  Technology  150        30      22                         98       8   150 - 30 - 22 = 98

  Daniel has 12h of annual leave left: Wed 8 paid, Fri 4 paid + 4 above the balance, kept paid after sign-off.
  Maya's Friday is unpaid leave.   Paid 12 + unpaid 6 + paid exception 4 = 22.

  Daniel, approved:  Mon 8 Nova, Tue 6 Nova + 2 Internal, Sat 3 Nova overtime    = 19 (Nova 17, overtime 3)
  Maya, waiting for Sarah's final approval:  Mon 6 Nova, Tue 4 Orbit             = 10 (Nova 6)
  Sarah, not submitted:  Mon 8 Internal                                          = in no report

  Nova plan:  Daniel 12, approved 17, difference +5.  Maya 6, approved 0, difference -6.  Total 18, 17, -1.

  Utilisation of Technology: 19 / 98 = 19.4%.
  Everyone else: 13 people with 40h, Devon 40h, Liam 20h = 580h; the holiday takes a fifth: 464.
  The organisation: 19 / (98 + 464) = 19 / 562 = 3.4%.
"""


@pytest.fixture()
def example(env):
    holiday(env, THU)
    env.adjust(DANIEL, 12 - 112, year=2026)
    request = env.request(DANIEL, "annual", WED, FRI)
    assert request["unpaid_hours"] == 4
    assert env.approve(SARAH, request, keep_paid=True, paid_reason=SECRET).status_code == 200
    assert env.act(NADIA, request, "signoff", approve=True, reason=SECRET, unpaid_hours=4).status_code == 200
    take(env, MAYA, FRI, code="unpaid")
    env.request(SARAH, "annual", WED)
    env.join("TECH-NOVA", DANIEL, 12, week=WEEK)
    env.join("TECH-NOVA", MAYA, 6, week=WEEK)

    daniel = sheet_of(env, DANIEL)
    added(env, daniel, MON, 8, project="TECH-NOVA")
    added(env, daniel, TUE, 6, project="TECH-NOVA")
    added(env, daniel, TUE, 2)
    added(env, daniel, WEEK, 3, project="TECH-NOVA", overtime=True)
    resp = submit(env, daniel, DANIEL, acknowledge_under_cap=True,
                  variance_reasons={project(env).id: "The release needed a second test round"})
    assert resp.status_code == 200, resp.text
    decide_all(env, ALEX)
    decide_all(env, SARAH)
    maya = sheet_of(env, MAYA)
    added(env, maya, MON, 6, MAYA, project="TECH-NOVA")
    added(env, maya, TUE, 4, MAYA, project="TECH-ORBIT")
    assert submit(env, maya, MAYA, acknowledge_under_cap=True).status_code == 200
    decide_all(env, ALEX)
    assert sheet_of(env, MAYA)["status"] == "pm_approved"
    added(env, sheet_of(env, SARAH), MON, 8, SARAH)
    return env


def test_the_same_example_gives_the_same_totals_in_all_four_views(example):
    env = example
    capacity = get(env, SARAH, "capacity").json()
    assert capacity["work_scope"] == "all"
    keys = ("scheduled_hours", "holiday_hours", "leave_hours", "available_hours", "pending_leave_hours",
            "approved_hours", "approved_overtime_hours", "submitted_hours")
    assert {r["user_name"]: tuple(r[k] for k in keys) for r in capacity["rows"]} == {
        "Alex Rivera": (40, 8, 0, 32, 0, 0, 0, 0),
        "Daniel Okafor": (40, 8, 16, 16, 0, 19, 3, 0),
        "Maya Fernando": (30, 6, 6, 18, 0, 0, 0, 10),
        "Sarah Chen": (40, 8, 0, 32, 8, 0, 0, 0),
    }
    assert tuple(capacity["totals"][k] for k in keys) == (150, 30, 22, 98, 8, 19, 3, 10)

    plan = get(env, ALEX, "planned-vs-actual", project_id=project(env).id).json()
    keys = ("planned_hours", "approved_hours", "approved_overtime_hours", "difference_hours", "submitted_hours",
            "variance_reason")
    assert {r["user_name"]: tuple(r[k] for k in keys) for r in plan["rows"]} == {
        "Daniel Okafor": (12, 17, 3, 5, 0, "The release needed a second test round"),
        "Maya Fernando": (6, 0, 0, -6, 6, None),
    }
    assert plan["totals"] == {"planned_hours": 18, "approved_hours": 17, "approved_overtime_hours": 3,
                              "submitted_hours": 6, "difference_hours": -1, "approved_without_plan_hours": 0}

    use = get(env, ELENA, "utilisation").json()
    figures = lambda r: (r["approved_hours"], r["available_hours"], r["utilisation_percent"])
    departments = {d["department_code"]: d for d in use["departments"]}
    assert figures(departments["technology"]) == (19, 98, 19.4) and len(departments) == 7
    assert figures(use["total"]) == (19, 562, 3.4) and use["total"]["submitted_hours"] == 10
    assert [(p["project_code"], p["project_name"], p["approved_hours"], p["submitted_hours"]) for p in use["projects"]
            ] == [("TECH-NOVA", "Nova", 17, 6), ("", "Internal", 2, 0), ("TECH-ORBIT", "Orbit", 0, 4)]
    assert [(t["type"], t["approved_hours"]) for t in use["work_types"]] == [("development", 19)]
    assert "Overtime counts as approved work" in use["formula"] and "÷ available hours" in use["formula"]

    summary = get(env, AMARA, "export/summary", department_code="technology").json()
    assert summary == {
        **WHOLE, "department_code": "technology", "time_zone": "Asia/Colombo", "row_count": 7,
        "work_hours": 16, "overtime_hours": 3, "leave_hours": 22, "paid_leave_hours": 12, "unpaid_leave_hours": 6,
        "paid_exception_hours": 4}
    _, rows = table(get(env, AMARA, "export", department_code="technology"))
    assert [(r["Email"], r["Date"], r["Record"], r["Category"], r["Project"], r["Hours"], r["Paid leave hours"],
             r["Unpaid leave hours"], r["Paid exception hours"], r["Status"]) for r in rows] == [
        (DANIEL, "2026-12-12", "Overtime", "development", "TECH-NOVA", "3.00", "", "", "", "Approved"),
        (DANIEL, "2026-12-14", "Work", "development", "TECH-NOVA", "8.00", "", "", "", "Approved"),
        (DANIEL, "2026-12-15", "Work", "development", "Internal", "2.00", "", "", "", "Approved"),
        (DANIEL, "2026-12-15", "Work", "development", "TECH-NOVA", "6.00", "", "", "", "Approved"),
        (DANIEL, "2026-12-16", "Leave", "Annual leave", "", "8.00", "8.00", "0.00", "0.00", "Approved"),
        (DANIEL, "2026-12-18", "Leave", "Annual leave", "", "8.00", "4.00", "0.00", "4.00", "Approved"),
        (MAYA, "2026-12-18", "Leave", "Unpaid leave", "", "6.00", "0.00", "6.00", "0.00", "Approved"),
    ]

    totals = capacity["totals"]
    assert totals["approved_hours"] == departments["technology"]["approved_hours"] == (
        summary["work_hours"] + summary["overtime_hours"])
    assert totals["leave_hours"] == summary["leave_hours"]
    assert totals["available_hours"] == departments["technology"]["available_hours"]
    assert plan["totals"]["approved_hours"] == use["projects"][0]["approved_hours"] == sum(
        float(r["Hours"]) for r in rows if r["Project"] == "TECH-NOVA")

    for who, report, extra in ((SARAH, "capacity", {}), (ALEX, "capacity", {}), (ELENA, "utilisation", {}),
                               (ALEX, "planned-vs-actual", {"project_id": project(env).id})):
        text = get(env, who, report, **extra).text
        assert not [w for w in LEAVE_WORDS if w in text], report
    text = get(env, NADIA, "export").text
    assert SECRET not in text and WHY not in text and "second test round" not in text


# ---------- Capacity (US13) ----------


def test_us13_project_manager_sees_members_and_only_own_project_hours(example):
    env = example
    env.join("TECH-ORBIT", MAYA)
    env.db.query(Project).filter_by(code="TECH-ORBIT").update({"project_manager_id": env.uid(NINA)})
    env.db.commit()
    seen = get(env, ALEX, "capacity").json()
    assert seen["work_scope"] == "own_projects"
    rows = {r["user_name"]: r for r in seen["rows"]}
    assert set(rows) == {"Daniel Okafor", "Maya Fernando"}
    assert (rows["Daniel Okafor"]["approved_hours"], rows["Maya Fernando"]["submitted_hours"]) == (17, 6)
    assert rows["Maya Fernando"]["available_hours"] == 18  # availability is the whole person's
    (only,) = get(env, NINA, "capacity", project_id=project(env, "TECH-ORBIT").id).json()["rows"]
    assert (only["user_name"], only["submitted_hours"]) == ("Maya Fernando", 4)
    # The sector manager may narrow the list to a project; the hours stay those of the whole person.
    rows = get(env, SARAH, "capacity", project_id=project(env).id).json()["rows"]
    assert [(r["user_name"], r["approved_hours"]) for r in rows] == [("Daniel Okafor", 19), ("Maya Fernando", 0)]


def test_us13_project_manager_sees_only_the_weeks_of_a_membership(env):
    env.join("TECH-NOVA", DANIEL)
    env.db.query(ProjectMembership).filter_by(user_id=env.uid(DANIEL)).update(
        {"start_date": FRI + timedelta(days=5), "end_date": FRI + timedelta(days=6)})
    env.db.commit()
    seen = get(env, ALEX, "capacity", end=str(FRI + timedelta(days=14))).json()
    assert [r["week_start"] for r in seen["rows"] if r["user_name"] == "Daniel Okafor"] == [str(WEEK + timedelta(days=7))]


def test_us13_cancellation_request_still_counts_and_a_later_holiday_replaces_leave_everywhere(env):
    request = take(env, DANIEL, WED, THU)
    env.db.get(LeaveRequest, request["id"]).status = "cancellation_requested"
    env.db.commit()
    daniel = lambda: rows_of(get(env, SARAH, "capacity").json())["Daniel Okafor", str(WEEK)]
    exported = lambda: get(env, NADIA, "export/summary").json()["leave_hours"]
    assert (daniel()["leave_hours"], daniel()["available_hours"], exported()) == (16, 24, 16)
    holiday(env, THU)
    assert (daniel()["leave_hours"], daniel()["holiday_hours"], daniel()["available_hours"], exported()) == (8, 8, 24, 8)


def test_known_limit_a_change_of_weekly_hours_moves_past_capacity_but_not_the_export(example):
    edit(example, DANIEL, weekly_capacity_hours=20)
    row = rows_of(get(example, SARAH, "capacity").json())["Daniel Okafor", str(WEEK)]
    assert (row["scheduled_hours"], row["holiday_hours"], row["leave_hours"], row["available_hours"]) == (20, 4, 8, 8)
    assert get(example, NADIA, "export/summary").json()["leave_hours"] == 22  # as charged: 16 Daniel + 6 Maya


def test_us13_people_who_join_leave_or_are_deactivated(env):
    edit(env, DANIEL, contract_start_date=WED)
    edit(env, MAYA, contract_end_date=MON)
    take(env, ALEX, THU)
    # Deactivated on Tuesday 23:30 in Colombo (18:00 UTC); the later contract end does not matter.
    edit(env, ALEX, is_active=False, contract_end_date=FRI)
    env.db.add(AccountRequest(
        request_type="deactivation", status="approved", requested_by_user_id=env.uid(NADIA),
        target_user_id=env.uid(ALEX), reason="Left", reviewed_at=datetime(2026, 12, 15, 18, tzinfo=timezone.utc)))
    env.db.commit()
    add_sheet(env, MAYA, "approved", (FRI, 5, None), week=WEEK)
    rows = rows_of(get(env, SARAH, "capacity", end=str(FRI + timedelta(days=7))).json())
    second = str(WEEK + timedelta(days=7))
    scheduled = {key: r["scheduled_hours"] for key, r in rows.items() if key[0] != "Sarah Chen"}
    assert scheduled == {("Daniel Okafor", str(WEEK)): 24, ("Daniel Okafor", second): 40,
                         ("Maya Fernando", str(WEEK)): 6, ("Alex Rivera", str(WEEK)): 16}
    assert rows["Alex Rivera", str(WEEK)]["leave_hours"] == 0  # leave after the last day counts nowhere
    assert get(env, NADIA, "export/summary").json()["leave_hours"] == 0
    assert rows["Maya Fernando", str(WEEK)]["approved_hours"] == 5  # recorded work is never dropped


def test_us13_without_a_contract_start_the_account_date_counts(env):
    # 22:00 UTC on Tuesday is Wednesday in Colombo
    edit(env, DANIEL, contract_start_date=None, created_at=datetime(2026, 12, 15, 22, tzinfo=timezone.utc))
    row = lambda **period: rows_of(get(env, SARAH, "capacity", **period).json())
    assert row()["Daniel Okafor", str(WEEK)]["scheduled_hours"] == 24  # Wednesday to Friday
    assert not [k for k in row(start="2026-01-03", end="2026-01-09") if k[0] == "Daniel Okafor"]


def test_known_limit_the_gap_before_a_reactivation_counts_as_scheduled(env):
    for kind, day in (("deactivation", 14), ("reactivation", 17)):  # away from Tuesday, back on Thursday
        env.db.add(AccountRequest(
            request_type=kind, status="approved", requested_by_user_id=env.uid(NADIA), target_user_id=env.uid(DANIEL),
            reason="Break", reviewed_at=datetime(2026, 12, day, 5, tzinfo=timezone.utc)))
    env.db.commit()
    assert rows_of(get(env, SARAH, "capacity").json())["Daniel Okafor", str(WEEK)]["scheduled_hours"] == 40


def test_us13_capacity_arithmetic():
    person = lambda weekly=40.0, first=WEEK, last=None: EmployeeDTO("u", "e", "n", "d", "D", weekly, first, last)
    off = lambda kind, hours: TimeOff(MON, kind, Decimal(hours), None, None)
    (day,) = capacity_days(person(), [off("leave", 4), off("leave", 5), off("pending", 8)], MON, MON)
    assert (day.leave, day.available, day.pending) == (8, 0, 8)  # never below zero
    assert sum(d.scheduled for d in capacity_days(person(37.0), [], WEEK, FRI)) == Decimal("36.25")  # quarters
    assert capacity_days(person(first=WED, last=TUE), [], WEEK, FRI) == []
    assert (utilisation_percent(Decimal(12), Decimal(8)), utilisation_percent(Decimal(3), Decimal(0))) == (150, None)
    assert [utilisation_percent(Decimal(h), Decimal(100)) for h in ("12.25", "12.24", "12.35")] == [12.3, 12.2, 12.4]


# ---------- Planned versus actual (US20) ----------


def test_us20_not_set_is_not_zero_and_totals_reconcile(env):
    env.join("TECH-NOVA", DANIEL)
    env.join("TECH-NOVA", MAYA, 0, week=WEEK)
    add_sheet(env, DANIEL, "approved", (MON, 7, "TECH-NOVA"), (TUE, 1, None))
    plan = get(env, SARAH, "planned-vs-actual", project_id=project(env).id).json()
    assert {r["user_name"]: (r["planned_hours"], r["approved_hours"], r["difference_hours"]) for r in plan["rows"]} == {
        "Daniel Okafor": (None, 7, None), "Maya Fernando": (0, 0, 0)}
    totals = plan["totals"]
    assert (totals["planned_hours"], totals["difference_hours"], totals["approved_without_plan_hours"]) == (0, 0, 7)
    assert totals["approved_hours"] == 7

    env.db.query(ProjectAllocation).delete()
    env.db.commit()
    totals = get(env, SARAH, "planned-vs-actual", project_id=project(env).id).json()["totals"]
    assert (totals["planned_hours"], totals["difference_hours"]) == (None, None)


def test_us20_a_submitted_week_keeps_the_plan_its_reason_was_given_for(example):
    env = example
    env.db.query(ProjectAllocation).update({"hours": 17})
    env.db.commit()
    read = lambda: rows_of(get(env, ALEX, "planned-vs-actual", project_id=project(env).id).json())[
        "Daniel Okafor", str(WEEK)]
    assert (read()["planned_hours"], read()["difference_hours"]) == (12, 5)
    env.db.query(Timesheet).filter_by(user_id=env.uid(DANIEL)).update({"status": "returned"})
    env.db.commit()
    assert (read()["planned_hours"], read()["approved_hours"], read()["submitted_hours"], read()["variance_reason"]
            ) == (17, 0, 0, None)  # open again: today's plan, and no old reason


def test_us20_a_plan_set_after_submission_counts_when_none_was_saved(env):
    env.join("TECH-NOVA", DANIEL)
    sheet = sheet_of(env, DANIEL)
    added(env, sheet, MON, 8, project="TECH-NOVA")
    assert submit(env, sheet, DANIEL, acknowledge_under_cap=True).status_code == 200
    decide_all(env, ALEX)
    decide_all(env, SARAH)
    read = lambda: get(env, ALEX, "planned-vs-actual", project_id=project(env).id).json()
    keys = ("planned_hours", "approved_hours", "difference_hours")
    assert [tuple(r[k] for k in keys) for r in read()["rows"] if r["user_name"] == "Daniel Okafor"] == [(None, 8, None)]
    assert read()["totals"]["approved_without_plan_hours"] == 8
    env.join("TECH-NOVA", DANIEL, 2, week=WEEK)  # far below the 8h, yet nobody was asked for a reason
    row = rows_of(read())["Daniel Okafor", str(WEEK)]
    assert (*(row[k] for k in keys), row["variance_reason"]) == (2, 8, 6, None)
    totals = read()["totals"]
    assert (*(totals[k] for k in keys), totals["approved_without_plan_hours"]) == (2, 8, 6, 0)


# ---------- Utilisation (US25) ----------


def test_us25_over_one_hundred_and_not_applicable(env):
    for day in (MON, TUE, WED, THU):
        holiday(env, day)
    edit(env, SARAH, contract_end_date=WEEK - timedelta(days=30))
    edit(env, ALEX, contract_end_date=WEEK - timedelta(days=30))
    edit(env, MAYA, contract_end_date=WEEK - timedelta(days=30))
    add_sheet(env, DANIEL, "approved", (WEEK, 12, "TECH-NOVA", "Client  Meeting", ["overtime"]),
              (FRI, 8, None, "client meeting", []))
    use = get(env, ELENA, "utilisation").json()
    tech = next(d for d in use["departments"] if d["department_code"] == "technology")
    assert (tech["available_hours"], tech["approved_hours"], tech["utilisation_percent"]) == (8, 20, 250)
    assert [(t["approved_hours"]) for t in use["work_types"]] == [20]  # one type, however it is typed
    assert "Daniel" not in str(use) and SECRET not in str(use)

    sunday = str(WEEK + timedelta(days=1))
    use = get(env, ELENA, "utilisation", start=str(WEEK), end=sunday).json()
    assert (use["total"]["available_hours"], use["total"]["approved_hours"], use["total"]["utilisation_percent"]) == (
        0, 12, None)


# ---------- Export (US22) ----------


def test_us22_only_finally_approved_time_and_approved_leave(env):
    for who, status in ((DANIEL, "submitted"), (MAYA, "pm_approved"), (ALEX, "returned"), (SARAH, "draft")):
        add_sheet(env, who, status, (MON, 5, None))
    env.request(DANIEL, "annual", WED)
    assert get(env, NADIA, "export/summary").json()["row_count"] == 0
    head, rows = table(get(env, NADIA, "export"))
    assert rows == [] and head["Period"] == "2026-12-12 to 2026-12-18" and head["Department"] == "All"
    assert head["Time zone"].startswith("Asia/Colombo") and head["Created"].endswith("+05:30")
    assert datetime.fromisoformat(head["Created"]).tzinfo


def leave_figures(env, who_name):
    """(capacity leave, export leave, paid, unpaid, paid exception) of the only person on leave"""
    out = get(env, NADIA, "export/summary").json()
    capacity = rows_of(get(env, SARAH, "capacity").json())[who_name, str(WEEK)]["leave_hours"]
    return (capacity, *(out[k] for k in (
        "leave_hours", "paid_leave_hours", "unpaid_leave_hours", "paid_exception_hours")))


@pytest.mark.parametrize("kept_paid, before, after", [
    (False, (24, 24, 12, 12, 0), (16, 16, 12, 4, 0)),
    (True, (24, 24, 12, 0, 12), (16, 16, 12, 0, 4)),
])
def test_us22_paid_exception_decision_and_a_removed_day(env, monkeypatch, kept_paid, before, after):
    """12h left, 24h asked: Wed 8 paid, Thu 4 + 4 above, Fri 8 above. Wed's 8 paid hours then move to Thu and Fri."""
    monkeypatch.setattr("app.modules.timesheets.router.business_today", lambda: FRI)
    env.adjust(DANIEL, 12 - 112, year=2026)
    request = env.request(DANIEL, "annual", WED, FRI)
    assert env.approve(SARAH, request, keep_paid=True, paid_reason=SECRET).status_code == 200
    assert leave_figures(env, "Daniel Okafor") == (0, 0, 0, 0, 0)  # waits for sign-off: pending
    resp = env.act(NADIA, request, "signoff", approve=kept_paid, reason=SECRET, unpaid_hours=12)
    assert resp.status_code == 200, resp.text
    assert leave_figures(env, "Daniel Okafor") == before
    resp = env.client.post("/api/timesheets/leave-corrections", headers=env.h(NADIA), json={
        "leave_request_id": request["id"], "action": "remove_days", "days": [str(WED)], "reason": SECRET})
    assert resp.status_code == 200, resp.text
    assert leave_figures(env, "Daniel Okafor") == after


def test_us22_half_a_day_and_cancelled_leave(env):
    request = take(env, MAYA, THU, part="morning")
    assert leave_figures(env, "Maya Fernando") == (3, 3, 3, 0, 0)
    assert env.act(MAYA, request, "cancel").status_code == 200
    assert leave_figures(env, "Maya Fernando") == (3, 3, 3, 0, 0)  # valid until the manager agrees
    assert env.act(SARAH, request, "cancellation", approve=True).status_code == 200
    assert leave_figures(env, "Maya Fernando") == (0, 0, 0, 0, 0)


@pytest.mark.parametrize("text, cell", [
    ("=1+1", "'=1+1"), ("+1", "'+1"), ("-1", "'-1"), ("@SUM(A1)", "'@SUM(A1)"),
    ("\tx", "'\tx"), ("\rx", "' x"), (" =1", "' =1"), ("\n=1", "' =1"), ("\u00a0=1", "'\u00a0=1"),
    ("\u200b=1", "'\u200b=1"), ("\ufeff@x", "'\ufeff@x"), ("\uff1d1", "'\uff1d1"),
    ("Ann\n=1", "Ann =1"), ("O'Neil-Smith", "O'Neil-Smith"), ("a=b", "a=b"), ("", ""), ("   ", "   "),
    (None, ""), (Decimal("7.5"), "7.50"), (date(2026, 12, 14), "2026-12-14"),
])
def test_us22_cells_never_start_a_formula(text, cell):
    assert csv_cell(text) == cell


def test_us22_every_text_column_is_safe(env):
    env.join("TECH-NOVA", DANIEL)
    take(env, DANIEL, WED)
    edit(env, DANIEL, full_name='\n=HYPERLINK("http://x","y")', email="+daniel@surge.global")
    env.db.query(Project).filter_by(code="TECH-NOVA").update({"code": "-NOVA"})
    env.db.query(LeaveType).filter_by(code="annual").update({"name": " @Annual"})
    env.db.query(Department).filter_by(code="technology").update({"name": "=Tech"})
    env.db.add(Timesheet(id="s", user_id=env.db.query(User).filter_by(email="+daniel@surge.global").one().id,
                         week_start=WEEK, status="approved"))
    env.db.flush()
    env.db.add(TimesheetLine(timesheet_id="s", day=MON, project_id=project(env, "-NOVA").id, type="\t=dev",
                             hours=2, source="manual", status="confirmed"))
    env.db.commit()
    resp = get(env, NADIA, "export")
    _, rows = table(resp)
    assert [(r["Employee"], r["Email"], r["Department"], r["Category"], r["Project"]) for r in rows] == [
        ("' =HYPERLINK(\"http://x\",\"y\")", "'+daniel@surge.global", "'=Tech", "'\t=dev", "'-NOVA"),
        ("' =HYPERLINK(\"http://x\",\"y\")", "'+daniel@surge.global", "'=Tech", "' @Annual", ""),
    ]
    assert resp.headers["content-type"].startswith("text/csv") and "attachment" in resp.headers["content-disposition"]


def test_us22_one_audit_row_without_content(example):
    env = example
    get(env, NADIA, "export/summary")
    assert audits(env, "report.exported") == []
    get(env, NADIA, "export")
    (row,) = audits(env, "report.exported")
    assert row.metadata_json == {**WHOLE, "department_code": None, "row_count": 7}
    assert row.detail == "Exported approved time and leave from 2026-12-12 to 2026-12-18: 7 rows"


# ---------- Rights and limits ----------


def test_each_role_is_refused_outside_its_scope(env):
    nova, lumen = project(env).id, project(env, "DES-LUMEN").id
    refused = [
        *((who, "capacity", {}) for who in (ELENA, NADIA, AMARA, MARCUS, DANIEL, MAYA)),
        (SARAH, "capacity", {"project_id": lumen}), (ALEX, "capacity", {"project_id": lumen}),
        *((who, "planned-vs-actual", {"project_id": nova}) for who in (ELENA, NADIA, MARCUS, NINA, CLAIRE, MAYA)),
        *((who, "utilisation", {}) for who in (SARAH, ALEX, NADIA, MARCUS, DANIEL)),
        *((who, report, {}) for report in ("export", "export/summary") for who in (ELENA, SARAH, ALEX, MARCUS, MAYA)),
    ]
    for n, (who, report, extra) in enumerate(refused, 1):
        get(env, who, report, 403, **extra)
        denied = audits(env, "rbac.denied")
        assert len(denied) == n and denied[-1].status == "denied", (who, report)
    assert audits(env, "report.exported") == []
    assert env.client.get("/api/reports/capacity", params=WHOLE).status_code == 401
    get(env, SARAH, "planned-vs-actual", 404, project_id="missing")
    assert get(env, TARA, "capacity").json()["rows"] == []  # a project manager without projects
    names = {r["user_name"] for r in get(env, CLAIRE, "capacity").json()["rows"]}
    assert names == {"Claire Wijesinghe", "Liam Perera", "Nina Kaur"}  # Liam and Claire have no tools


def test_a_former_project_manager_is_refused(env):
    nova = project(env).id
    get(env, ALEX, "planned-vs-actual", project_id=nova)
    edit(env, DANIEL, role="project_manager")
    resp = env.client.patch(f"/api/projects/{nova}/pm", headers=env.h(SARAH), json={
        "project_manager_id": env.uid(DANIEL), "reason": "Handover"})
    assert resp.status_code == 200, resp.text
    get(env, ALEX, "planned-vs-actual", 403, project_id=nova)
    get(env, ALEX, "capacity", 403, project_id=nova)
    assert len(audits(env, "rbac.denied")) == 2
    get(env, DANIEL, "planned-vs-actual", project_id=nova)


def test_period_limits(env):
    nova = project(env).id
    for who, report, extra in ((SARAH, "capacity", {}), (SARAH, "planned-vs-actual", {"project_id": nova}),
                               (ELENA, "utilisation", {}), (NADIA, "export", {}), (NADIA, "export/summary", {})):
        get(env, who, report, 422, start=str(FRI), end=str(WEEK), **extra)
        get(env, who, report, 422, end=str(WEEK + timedelta(days=MAX_DAYS + 5)), **extra)
        get(env, who, report, end="9999-12-31", start="9999-12-25", **extra)
        if report in ("capacity", "planned-vs-actual"):
            get(env, who, report, 422, start=str(MON), **extra)
            get(env, who, report, 422, end=str(THU), **extra)
    for who, report in ((ELENA, "utilisation"), (NADIA, "export"), (NADIA, "export/summary")):
        get(env, who, report, start="2026-01-01", end="2027-01-01")  # 366 days, both ends included
        get(env, who, report, 422, start="2026-01-01", end="2027-01-02")  # 367
    get(env, ELENA, "utilisation", start="0001-01-01", end="0001-01-07")
    get(env, NADIA, "export", 422, department_code="nowhere")


def test_statements_do_not_grow_with_people_or_weeks(env):
    nova = project(env).id
    reports = ((SARAH, "capacity", {}), (ALEX, "capacity", {}), (ALEX, "planned-vs-actual", {"project_id": nova}),
               (ELENA, "utilisation", {}), (NADIA, "export/summary", {}), (NADIA, "export", {}))
    statements = []
    count = lambda *args: statements.append(args[2])

    def measure(end):
        result = []
        for who, report, extra in reports:
            env.h(who)
            statements.clear()
            get(env, who, report, end=str(end), **extra)
            result.append(len(statements))
        return result

    engine = env.db.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        before = measure(FRI)
        technology = env.db.query(Department).filter_by(code="technology").one().id
        for n in range(20):
            person = User(email=f"extra{n}@surge.global", full_name=f"Extra {n}", password_hash="x", role="employee",
                          department_id=technology, contract_start_date=date(2026, 1, 1))
            env.db.add(person)
            env.db.flush()
            env.db.add(UserPrivacySetting(user_id=person.id))
            env.db.commit()
            env.join("TECH-NOVA", person.email, 4, week=WEEK)
            add_sheet(env, person.email, "approved", (MON, 4, "TECH-NOVA"), (TUE, 4, None))
        after = measure(FRI + timedelta(days=7 * 20))
    finally:
        event.remove(engine, "before_cursor_execute", count)
    print("statements", dict(zip([f"{w} {r}" for w, r, _ in reports], after)))
    assert before == after and max(after) <= 12
