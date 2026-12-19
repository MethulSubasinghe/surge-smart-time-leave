from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.modules.identity import models as _identity_models  # noqa: F401
from app.modules.identity.models import Department, EmploymentType, User, UserRole
from app.modules.integrations import models as _integrations_models  # noqa: F401
from app.modules.integrations.contracts import RawActivityLogDTO
from app.modules.projects import models as _projects_models  # noqa: F401
from app.modules.projects.contracts import ProjectSummaryDTO
from app.modules.projects.models import Project, ProjectMember, ProjectStatus
from app.modules.timesheets import models as _timesheets_models  # noqa: F401
from app.modules.timesheets.grouping import (
    BUSINESS_TZ,
    business_today,
    day_cap_hours,
    group_logs_and_calculate_duration,
    weekly_cap_hours,
)
from app.modules.timesheets.models import EntrySource, Timesheet, TimesheetEntry, TimesheetStatus
from app.modules.timesheets.schemas import TimesheetEntryCreate, TimesheetEntryUpdate
from app.modules.timesheets.service import timesheet_service


def _dt(d: date, hour: int, minute: int = 0) -> datetime:
    """Create a UTC datetime corresponding to the given Asia/Colombo local time."""
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)


def _project(pid: str = "proj-1", code: str = "NOVA", repo: str = "surge-org/nova") -> ProjectSummaryDTO:
    return ProjectSummaryDTO(
        id=pid,
        code=code,
        name="Project Nova",
        department_code="technology",
        department_name="Technology",
        github_repo=repo,
        project_manager_id="pm-1",
        project_manager_name="Alex Rivera",
        project_manager_email="alex@surge.global",
        pm_detected=True,
        status="active",
    )


def test_realistic_workday_jira_window_meeting_overlap_and_lunch():
    tue = date(2026, 12, 15)  # Tuesday
    proj = _project()
    logs = [
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-42:1",
            title="[NOVA-42] Build billing engine",
            project_hint="NOVA",
            activity_date=tue,
            started_at=_dt(tue, 9, 0),
            metadata={
                "issue_key": "NOVA-42",
                "kind": "changelog",
                "role": "both",
                "changes": [{"field": "status", "from": "To Do", "to": "In Progress"}],
                "change": "status: To Do -> In Progress",
            },
        ),
        RawActivityLogDTO(
            provider="google_calendar",
            external_id="gcal:meet-1",
            title="NOVA Sprint Sync",
            project_hint="",
            activity_date=tue,
            started_at=_dt(tue, 10, 0),
            ended_at=_dt(tue, 11, 0),
            duration_minutes=60,
            metadata={"kind": "calendar_event", "response_status": "accepted"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:commit:1",
            title="nova: NOVA-42 implement ledger",
            project_hint="surge-org/nova",
            activity_date=tue,
            started_at=_dt(tue, 10, 30),
            metadata={"kind": "commit", "branch": "feat/NOVA-42"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:commit:2",
            title="nova: NOVA-42 add unit tests",
            project_hint="surge-org/nova",
            activity_date=tue,
            started_at=_dt(tue, 11, 45),
            metadata={"kind": "commit", "branch": "feat/NOVA-42"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:pr:7",
            title="PR #7: NOVA-42 billing engine",
            project_hint="surge-org/nova",
            activity_date=tue,
            started_at=_dt(tue, 14, 0),
            metadata={"kind": "pull_request", "branch": "feat/NOVA-42 -> main"},
        ),
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-42:2",
            title="[NOVA-42] Build billing engine",
            project_hint="NOVA",
            activity_date=tue,
            started_at=_dt(tue, 15, 30),
            metadata={
                "issue_key": "NOVA-42",
                "kind": "changelog",
                "role": "both",
                "changes": [{"field": "status", "from": "In Progress", "to": "In Review"}],
                "change": "status: In Progress -> In Review",
            },
        ),
    ]

    entries = group_logs_and_calculate_duration(
        logs,
        [proj],
        week_start=date(2026, 12, 14),
        week_end=date(2026, 12, 20),
        weekly_capacity_hours=40.0,
    )

    assert len(entries) == 2
    by_src = {e.source: e for e in entries}
    assert by_src[EntrySource.GOOGLE_CALENDAR].hours == 1.0
    jira_entry = by_src[EntrySource.JIRA_GITHUB]
    assert jira_entry.hours == 5.0
    assert "overlap trimmed" in jira_entry.notes
    assert "weak" not in jira_entry.notes


def test_other_person_closing_assigned_jira_ticket_and_actor_move_on_others_issue():
    wed = date(2026, 12, 16)
    proj = _project()
    logs = [
        # Dev opens own ticket at 09:00
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-9:1",
            title="[NOVA-9] Fix API timeout",
            project_hint="NOVA",
            activity_date=wed,
            started_at=_dt(wed, 9, 0),
            metadata={
                "issue_key": "NOVA-9",
                "kind": "changelog",
                "role": "both",
                "changes": [{"field": "status", "from": "To Do", "to": "In Progress"}],
            },
        ),
        # QA/PM moves dev's assigned ticket to Done at 11:00 (role="assignee") -> must close window at 11:00!
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-9:2",
            title="[NOVA-9] Fix API timeout",
            project_hint="NOVA",
            activity_date=wed,
            started_at=_dt(wed, 11, 0),
            metadata={
                "issue_key": "NOVA-9",
                "kind": "changelog",
                "role": "assignee",
                "changes": [{"field": "status", "from": "In Progress", "to": "Done"}],
            },
        ),
        # Dev reviews & moves someone ELSE's ticket to In Progress at 15:00 (role="actor") -> 0.50h point, NOT a multi-hour window!
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:hist:NOVA-99:1",
            title="[NOVA-99] Teammate ticket",
            project_hint="NOVA",
            activity_date=wed,
            started_at=_dt(wed, 15, 0),
            metadata={
                "issue_key": "NOVA-99",
                "kind": "changelog",
                "role": "actor",
                "changes": [{"field": "status", "from": "In Review", "to": "In Progress"}],
            },
        ),
    ]

    entries = group_logs_and_calculate_duration(
        logs, [proj], week_start=date(2026, 12, 14), week_end=date(2026, 12, 20), weekly_capacity_hours=40.0
    )
    by_key = {e.task_key: e for e in entries}
    assert by_key["NOVA-9"].hours == 2.0
    assert "weak" in by_key["NOVA-9"].notes
    assert by_key["NOVA-99"].hours == 0.5
    assert "estimated session" in by_key["NOVA-99"].notes


def test_surge_portal_uses_15m_lead_in_and_github_uses_30m_lead_in():
    thu = date(2026, 12, 17)
    proj = _project()
    logs = [
        # Single HR/IT portal approval action -> 15m (0.25h), not 0.50h
        RawActivityLogDTO(
            provider="surge_portal",
            external_id="portal:evt-1",
            title="Approved onboarding request",
            project_hint="",
            activity_date=thu,
            started_at=_dt(thu, 10, 0),
            metadata={"issue_key": "IT-PROVISION", "workflow_title": "IT Account Provisioning"},
        ),
        # Two GitHub commits 75m apart (< 2h gap) -> [13:30, 15:15] = 1.75h
        RawActivityLogDTO(
            provider="github",
            external_id="gh:c1",
            title="nova: NOVA-55 scaffold endpoint",
            project_hint="surge-org/nova",
            activity_date=thu,
            started_at=_dt(thu, 14, 0),
            metadata={"kind": "commit"},
        ),
        RawActivityLogDTO(
            provider="github",
            external_id="gh:c2",
            title="nova: NOVA-55 wire validation",
            project_hint="surge-org/nova",
            activity_date=thu,
            started_at=_dt(thu, 15, 15),
            metadata={"kind": "commit"},
        ),
    ]

    entries = group_logs_and_calculate_duration(
        logs, [proj], week_start=date(2026, 12, 14), week_end=date(2026, 12, 20), weekly_capacity_hours=40.0
    )
    by_src = {e.source: e for e in entries}
    assert by_src[EntrySource.SURGE_PORTAL].hours == 0.25
    assert by_src[EntrySource.GITHUB].hours == 1.75


def test_flexible_daily_cap_weekly_cap_and_weekend_rules():
    mon = date(2026, 12, 14)
    sat = date(2026, 12, 19)
    sun = date(2026, 12, 20)
    proj = _project()
    logs = [
        # Open Jira window spanning Mon 09:00 through Sun 17:00 (5 weekdays x 7.5h = 37.5h raw; skips Sat/Sun!)
        RawActivityLogDTO(
            provider="jira",
            external_id="jira:m1",
            title="[NOVA-1] Week-long feature",
            project_hint="NOVA",
            activity_date=mon,
            started_at=_dt(mon, 9, 0),
            metadata={"issue_key": "NOVA-1", "kind": "changelog", "role": "both", "status_from": "To Do", "status_to": "In Progress"},
        ),
        # Real Saturday commit -> allowed on weekend as long as weekly cap has room!
        RawActivityLogDTO(
            provider="github",
            external_id="gh:sat",
            title="nova: NOVA-77 weekend hotfix",
            project_hint="surge-org/nova",
            activity_date=sat,
            started_at=_dt(sat, 11, 0),
            metadata={"kind": "commit"},
        ),
    ]

    # Intern (30h/wk): Mon=7.5h, Tue=7.5h, Wed=7.5h, Thu=7.5h -> hits 30.0h weekly cap; Fri & Sat get 0h!
    intern_entries = group_logs_and_calculate_duration(
        logs, [proj], week_start=mon, week_end=sun, weekly_capacity_hours=30.0
    )
    assert sum(e.hours for e in intern_entries) == 30.0
    assert [e.hours for e in intern_entries] == [7.5, 7.5, 7.5, 7.5]

    # Full-time (40h/wk): Mon-Fri = 37.5h (no Jira window on Sat/Sun), PLUS Saturday real commit = 0.5h (38.0h total)
    ft_entries = group_logs_and_calculate_duration(
        logs, [proj], week_start=mon, week_end=sun, weekly_capacity_hours=40.0
    )
    assert sum(e.hours for e in ft_entries) == 38.0
    sat_entries = [e for e in ft_entries if e.entry_date == sat]
    assert len(sat_entries) == 1
    assert sat_entries[0].source == EntrySource.GITHUB
    assert sat_entries[0].hours == 0.5


def test_tentative_and_declined_calendar_events():
    fri = date(2026, 12, 18)
    proj = _project()
    logs = [
        RawActivityLogDTO(
            provider="google_calendar",
            external_id="gcal:declined",
            title="NOVA Declined Call",
            project_hint="",
            activity_date=fri,
            started_at=_dt(fri, 10, 0),
            ended_at=_dt(fri, 11, 0),
            duration_minutes=60,
            metadata={"kind": "calendar_event", "response_status": "declined"},
        ),
        RawActivityLogDTO(
            provider="google_calendar",
            external_id="gcal:tentative",
            title="NOVA Optional Demo",
            project_hint="",
            activity_date=fri,
            started_at=_dt(fri, 14, 0),
            ended_at=_dt(fri, 14, 45),
            duration_minutes=45,
            metadata={"kind": "calendar_event", "response_status": "tentative"},
        ),
    ]
    entries = group_logs_and_calculate_duration(
        logs, [proj], week_start=date(2026, 12, 14), week_end=date(2026, 12, 20), weekly_capacity_hours=40.0
    )
    assert len(entries) == 1
    assert entries[0].title == "NOVA Optional Demo"
    assert entries[0].hours == 0.75
    assert "did you attend?" in entries[0].notes


def test_service_enforces_quarter_hours_flexible_daily_cap_weekly_cap_future_and_membership():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        dept = Department(code="technology", name="Technology", kind="sector")
        db.add(dept)
        db.flush()

        pm = User(
            email="pm@surge.global",
            full_name="Alex PM",
            password_hash="x",
            role=UserRole.PROJECT_MANAGER.value,
            department_id=dept.id,
            employment_type=EmploymentType.FULL_TIME.value,
            weekly_capacity_hours=40.0,
            is_active=True,
        )
        intern = User(
            email="intern@surge.global",
            full_name="Maya Intern",
            password_hash="x",
            role=UserRole.EMPLOYEE.value,
            department_id=dept.id,
            employment_type=EmploymentType.INTERN.value,
            weekly_capacity_hours=30.0,  # 10.0h daily flex cap, 30.0h weekly cap
            is_active=True,
        )
        db.add_all([pm, intern])
        db.flush()

        proj_assigned = Project(
            code="NOVA",
            jira_project_id="10001",
            name="Project Nova",
            department_code="technology",
            department_name="Technology",
            status=ProjectStatus.ACTIVE.value,
            created_by_user_id=pm.id,
            project_manager_id=pm.id,
        )
        proj_other = Project(
            code="ORBIT",
            jira_project_id="10002",
            name="Project Orbit",
            department_code="technology",
            department_name="Technology",
            status=ProjectStatus.ACTIVE.value,
            created_by_user_id=pm.id,
            project_manager_id=pm.id,
        )
        db.add_all([proj_assigned, proj_other])
        db.flush()

        db.add(
            ProjectMember(
                project_id=proj_assigned.id,
                user_id=intern.id,
                assigned_by_user_id=pm.id,
                is_active=True,
            )
        )
        db.flush()

        today = business_today()
        monday = today - timedelta(days=today.weekday())
        sunday = monday + timedelta(days=6)
        sheet = Timesheet(
            user_id=intern.id,
            week_start_date=monday,
            week_end_date=sunday,
            status=TimesheetStatus.DRAFT.value,
        )
        db.add(sheet)
        db.commit()

        assert day_cap_hours(30.0, monday) == Decimal("10.00")
        assert weekly_cap_hours(30.0) == Decimal("30.00")

        # 1. Non-quarter hours rejected (422)
        with pytest.raises(HTTPException) as exc:
            timesheet_service.add_entry(
                db,
                intern.id,
                sheet.id,
                TimesheetEntryCreate(entry_date=monday, project_id=proj_assigned.id, title="Coding", hours=1.1),
            )
        assert exc.value.status_code == 422
        assert "0.25h" in str(exc.value.detail)

        # 2. Unassigned project rejected (422)
        with pytest.raises(HTTPException) as exc:
            timesheet_service.add_entry(
                db,
                intern.id,
                sheet.id,
                TimesheetEntryCreate(entry_date=monday, project_id=proj_other.id, title="Wrong proj", hours=1.0),
            )
        assert exc.value.status_code == 422
        assert "not assigned" in str(exc.value.detail).lower()

        # 3. Future day rejected (422) when today < sunday
        if today < sunday:
            with pytest.raises(HTTPException) as exc:
                timesheet_service.add_entry(
                    db,
                    intern.id,
                    sheet.id,
                    TimesheetEntryCreate(entry_date=today + timedelta(days=1), project_id=None, title="Future", hours=1.0),
                )
            assert exc.value.status_code == 422
            assert "future" in str(exc.value.detail).lower()

        # 4. Intern CAN log an 8.0h flexible day (previously blocked at 6h!)
        out = timesheet_service.add_entry(
            db,
            intern.id,
            sheet.id,
            TimesheetEntryCreate(entry_date=monday, project_id=proj_assigned.id, title="Full day feature", hours=8.0),
        )
        assert out.total_hours == 8.0
        entry_id = out.entries[0].id

        # 5. Exceeding 10.0h daily flex cap rejected (8.0 + 2.25 = 10.25 > 10.0)
        with pytest.raises(HTTPException) as exc:
            timesheet_service.add_entry(
                db,
                intern.id,
                sheet.id,
                TimesheetEntryCreate(entry_date=monday, project_id=None, title="Overtime", hours=2.25),
            )
        assert exc.value.status_code == 422
        assert "daily cap" in str(exc.value.detail).lower()

        # 6. Exceeding 30.0h weekly cap across multiple days rejected
        if today >= monday + timedelta(days=3):
            timesheet_service.add_entry(
                db, intern.id, sheet.id,
                TimesheetEntryCreate(entry_date=monday + timedelta(days=1), project_id=proj_assigned.id, title="Tue work", hours=10.0),
            )
            timesheet_service.add_entry(
                db, intern.id, sheet.id,
                TimesheetEntryCreate(entry_date=monday + timedelta(days=2), project_id=proj_assigned.id, title="Wed work", hours=10.0),
            )
            with pytest.raises(HTTPException) as exc:
                timesheet_service.add_entry(
                    db, intern.id, sheet.id,
                    TimesheetEntryCreate(entry_date=monday + timedelta(days=3), project_id=proj_assigned.id, title="Thu over cap", hours=2.25),
                )
            assert exc.value.status_code == 422
            assert "weekly capacity" in str(exc.value.detail).lower()

            # Exactly 2.0h hits 30.0h weekly cap cleanly
            out_cap = timesheet_service.add_entry(
                db, intern.id, sheet.id,
                TimesheetEntryCreate(entry_date=monday + timedelta(days=3), project_id=proj_assigned.id, title="Thu finish", hours=2.0),
            )
            assert out_cap.total_hours == 30.0

        # 7. Cutting hours succeeds and validate_entries passes
        out_cut = timesheet_service.update_entry(
            db, intern.id, sheet.id, entry_id, TimesheetEntryUpdate(hours=7.5),
        )
        assert out_cut.total_hours <= 30.0

        db.expire_all()
        sheet_reloaded = db.get(Timesheet, sheet.id)
        assert sheet_reloaded is not None
        g_errs, e_errs = timesheet_service.validate_entries(db, sheet_reloaded)
        assert g_errs == []
        assert e_errs == {}

        # 8. Legacy bad DB row (non-quarter + unassigned project) caught by validate_entries
        bad_entry = TimesheetEntry(
            timesheet_id=sheet.id,
            entry_date=monday,
            project_id=proj_other.id,
            title="Legacy bad row",
            hours=0.01,
            source=EntrySource.MANUAL.value,
        )
        db.add(bad_entry)
        db.commit()
        db.expire_all()
        sheet_reloaded = db.get(Timesheet, sheet.id)
        assert sheet_reloaded is not None
        g_errs, e_errs = timesheet_service.validate_entries(db, sheet_reloaded)
        assert len(e_errs[bad_entry.id]) >= 2
    finally:
        db.close()
