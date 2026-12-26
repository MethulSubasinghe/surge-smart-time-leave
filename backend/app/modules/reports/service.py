"""Read-only reports. Everything comes from the contracts of the other modules (D1); nothing is stored here."""

import csv
import io
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import astuple, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.dates import BUSINESS_TZ
from app.modules.identity.contracts import EmployeeDTO, UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.leave.contracts import leave_contract, week_start as week_of
from app.modules.projects.contracts import ProjectSummaryDTO, projects_contract
from app.modules.reports.calculation import DayCapacity, capacity_days, csv_cell, utilisation_percent
from app.modules.reports.schemas import (
    CapacityHoursOut,
    CapacityOut,
    CapacityRowOut,
    DepartmentUtilisationOut,
    ExportSummaryOut,
    PlannedActualOut,
    PlannedActualRowOut,
    PlannedActualTotalsOut,
    ProjectUtilisationOut,
    UtilisationHoursOut,
    UtilisationOut,
    WorkTypeUtilisationOut,
)
from app.modules.timesheets.contracts import WorkHoursDTO, timesheets_contract

MAX_DAYS = 366  # proposed: one year, leap years included
FORMULA = (
    "Utilisation = approved work hours ÷ available hours × 100. "
    "Available hours = scheduled hours − public holidays − approved leave. "
    "Overtime counts as approved work but adds no available hours, so the result can be above 100%. "
    "Projects and work types are divided by the available hours of everyone, so each list adds up to the total. "
    "Scheduled hours use each person's current weekly hours, also for past weeks. "
    "Every day of the period counts, so days without approved timesheets yet make the result lower. "
    "Leadership keeps no timesheets but counts as available, which also makes the total lower."
)
EXPORT_COLUMNS = (
    "Employee", "Email", "Department", "Date", "Record", "Category", "Project",
    "Hours", "Paid leave hours", "Unpaid leave hours", "Paid exception hours", "Status",
)


@dataclass(frozen=True)
class ExportRow:
    """In the order of EXPORT_COLUMNS, without the status."""

    employee: str
    email: str
    department: str
    day: date
    record: str  # Work | Overtime | Leave
    category: str  # the work type or the leave type
    project: str
    hours: Decimal
    paid: Decimal | None = None  # the split is for leave only
    unpaid: Decimal | None = None
    paid_exception: Decimal | None = None


def _sum(hours: Iterable[Decimal | None]) -> Decimal:
    return sum((h for h in hours if h is not None), Decimal(0))


def _work(entries: list[WorkHoursDTO]) -> dict[str, Decimal]:
    return {
        "approved_hours": _sum(e.hours for e in entries if e.approved),
        "approved_overtime_hours": _sum(e.hours for e in entries if e.approved and e.overtime),
        "submitted_hours": _sum(e.hours for e in entries if not e.approved),
    }


def _capacity(days: list[DayCapacity]) -> dict[str, Decimal]:
    return {
        "scheduled_hours": _sum(d.scheduled for d in days),
        "holiday_hours": _sum(d.holiday for d in days),
        "leave_hours": _sum(d.leave for d in days),
        "available_hours": _sum(d.available for d in days),
        "pending_leave_hours": _sum(d.pending for d in days),
    }


def _utilisation(entries: list[WorkHoursDTO], available: Decimal) -> dict:
    work = _work(entries)
    return {**work, "available_hours": available,
            "utilisation_percent": utilisation_percent(work["approved_hours"], available)}


def _group[T, K: Hashable](items: Iterable[T], key: Callable[[T], K]) -> dict[K, list[T]]:
    groups: dict[K, list[T]] = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def _type_key(work_type: str) -> str:
    """Work types are typed by hand: "Development" and "development " are one."""
    return " ".join(work_type.split()).casefold()


def _check_period(start: date, end: date, *, whole_weeks: bool = False) -> None:
    problem = None
    if end < start:
        problem = "The end date cannot be before the start date."
    elif (end - start).days >= MAX_DAYS:
        problem = f"Choose a period of at most {MAX_DAYS} days."
    elif whole_weeks and (start.weekday() != 5 or end.weekday() != 4):
        problem = "Choose whole weeks: start on a Saturday and end on a Friday."
    if problem:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=problem)


def _weeks(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range(0, (end - start).days + 1, 7)]


class ReportService:
    def _get_actor_summary(self, db: Session, user_id: str) -> UserSummaryDTO:
        summary = identity_contract.get_user_summary(db, user_id)
        if summary is None or not summary.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or no longer exists.",
            )
        return summary

    def _deny(
        self, db: Session, actor: UserSummaryDTO, ctx: RequestContext, detail: str, *, metadata: dict | None = None
    ) -> None:
        identity_contract.record_audit_log(
            db,
            event_type="rbac.denied",
            status="denied",
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata or {},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def _permitted_project(
        self, db: Session, actor: UserSummaryDTO, project_id: str, ctx: RequestContext
    ) -> ProjectSummaryDTO:
        """The project's own manager or the manager of its sector, nobody else."""
        project = projects_contract.get_project_summary(db, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
        if not (
            (actor.is_project_manager and project.project_manager_id == actor.id)
            or (actor.is_sector_manager and project.department_code == actor.department_code)
        ):
            self._deny(db, actor, ctx, "Only the project's manager and its sector manager may view this report.",
                       metadata={"project_id": project.id})
        return project

    def _capacity_days(
        self, db: Session, people: Iterable[EmployeeDTO], start: date, end: date, *, include_pending: bool = False
    ) -> dict[str, list[DayCapacity]]:
        """
        By person. Leave, holidays and weekly hours are read as they are now, also for submitted weeks: the sheet
        keeps its own time off but not the weekly hours, and mixing old and new could make available hours negative.
        """
        people = list(people)
        time_off = leave_contract.time_off_by_person(
            db, weekly_hours={p.id: p.weekly_capacity_hours for p in people}, start=start, end=end,
            include_pending=include_pending)
        return {p.id: capacity_days(p, time_off[p.id], start, end) for p in people}

    # ---------- Team capacity (US13) ----------

    def team_capacity(
        self, db: Session, actor_user_id: str, start: date, end: date, project_id: str | None, ctx: RequestContext
    ) -> CapacityOut:
        actor = self._get_actor_summary(db, actor_user_id)
        if not (actor.is_sector_manager or actor.is_project_manager):
            self._deny(db, actor, ctx, "Team capacity is for sector managers and project managers.")
        if project_id is not None:
            project_ids = {self._permitted_project(db, actor, project_id, ctx).id}
        elif actor.is_project_manager:
            project_ids = {p.id for p in projects_contract.list_projects(db, project_manager_id=actor.id)}
        else:
            project_ids = None  # the whole sector
        _check_period(start, end, whole_weeks=True)

        weeks = _weeks(start, end)
        people = {p.id: p for p in identity_contract.list_employees(
            db, department_code=actor.department_code if actor.is_sector_manager else None)}
        if project_ids is None:
            shown = {(user_id, week) for user_id in people for week in weeks}
        else:
            # Only the weeks someone is on the project: a project manager has no say about the others.
            shown = {(m.user_id, week)
                     for m in projects_contract.list_memberships(db, project_ids=project_ids, start=start, end=end)
                     for week in weeks if m.user_id in people and m.covers_week(week)}
            people = {user_id: people[user_id] for user_id, _ in shown}

        entries = timesheets_contract.list_work_hours(db, start=start, end=end, user_ids=people)
        if actor.is_project_manager:
            entries = [e for e in entries if e.project_id in project_ids]
        work = _group(entries, lambda e: (e.user_id, week_of(e.day)))
        capacity = {
            (user_id, week): days
            for user_id, all_days in self._capacity_days(
                db, people.values(), start, end, include_pending=True).items()
            for week, days in _group(all_days, lambda d: week_of(d.day)).items()
        }
        # Before someone joins and after they leave there is no row, unless hours were worked all the same.
        keys = sorted(shown & (capacity.keys() | work.keys()), key=lambda k: (people[k[0]].full_name, k))
        return CapacityOut(
            start=start, end=end, work_scope="own_projects" if actor.is_project_manager else "all",
            rows=[CapacityRowOut(
                user_id=key[0], user_name=people[key[0]].full_name, week_start=key[1],
                **_capacity(capacity.get(key, [])), **_work(work.get(key, []))) for key in keys],
            totals=CapacityHoursOut(
                **_capacity([d for key in keys for d in capacity.get(key, [])]),
                **_work([e for key in keys for e in work.get(key, [])])),
        )

    # ---------- Planned versus actual (US20) ----------

    def planned_versus_actual(
        self, db: Session, actor_user_id: str, project_id: str, start: date, end: date, ctx: RequestContext
    ) -> PlannedActualOut:
        actor = self._get_actor_summary(db, actor_user_id)
        project = self._permitted_project(db, actor, project_id, ctx)
        _check_period(start, end, whole_weeks=True)

        work = _group(timesheets_contract.list_work_hours(db, start=start, end=end, project_id=project.id),
                      lambda e: (e.user_id, week_of(e.day)))
        # A submitted sheet keeps the plan its approvers compared, so a later change of the plan cannot hide a
        # difference or leave its reason unexplained. Without a saved plan, and so no reason, the current one counts.
        submitted = timesheets_contract.list_submitted_plans(db, project_id=project.id, start=start, end=end)
        planned = {(a.user_id, a.week_start): a.hours for a in projects_contract.list_project_allocations(
            db, project_id=project.id, start=start, end=end)}
        planned |= {key: s.allocated_hours for key, s in submitted.items()}
        members = {(m.user_id, week)
                   for m in projects_contract.list_memberships(db, project_ids=[project.id], start=start, end=end)
                   for week in _weeks(start, end) if m.covers_week(week)}

        names = {p.id: p.full_name for p in identity_contract.list_employees(db)}
        rows = []
        for key in sorted(members | planned.keys() | work.keys(), key=lambda k: (names[k[0]], k)):
            hours, plan = _work(work.get(key, [])), planned.get(key)
            rows.append(PlannedActualRowOut(
                user_id=key[0], user_name=names[key[0]], week_start=key[1], planned_hours=plan, **hours,
                difference_hours=None if plan is None else hours["approved_hours"] - plan,
                variance_reason=submitted[key].variance_reason if key in submitted else None))
        with_plan = [r for r in rows if r.planned_hours is not None]
        return PlannedActualOut(
            project_id=project.id, project_code=project.code, project_name=project.name, start=start, end=end,
            rows=rows,
            totals=PlannedActualTotalsOut(
                **_work([e for entries in work.values() for e in entries]),
                planned_hours=sum(r.planned_hours for r in with_plan) if with_plan else None,
                difference_hours=sum(r.difference_hours for r in with_plan) if with_plan else None,
                approved_without_plan_hours=sum(r.approved_hours for r in rows if r.planned_hours is None)),
        )

    # ---------- Utilisation (US25) ----------

    def utilisation(
        self, db: Session, actor_user_id: str, start: date, end: date, ctx: RequestContext
    ) -> UtilisationOut:
        """Aggregates only: no person is named."""
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_leadership:
            self._deny(db, actor, ctx, "Only Leadership may view organisational utilisation.")
        _check_period(start, end)

        people = {p.id: p for p in identity_contract.list_employees(db)}
        available = {user_id: _sum(d.available for d in days)
                     for user_id, days in self._capacity_days(db, people.values(), start, end).items()}
        everyone = _sum(available.values())
        entries = timesheets_contract.list_work_hours(db, start=start, end=end)

        by_department = _group(entries, lambda e: people[e.user_id].department_code)
        departments = [
            DepartmentUtilisationOut(
                department_code=code, department_name=members[0].department_name,
                **_utilisation(by_department.get(code, []), _sum(available[p.id] for p in members)))
            for code, members in _group(people.values(), lambda p: p.department_code).items()
        ]
        names = {p.id: p for p in projects_contract.list_projects(db)}
        projects = [
            ProjectUtilisationOut(
                project_id=project_id, project_code=names[project_id].code if project_id else "",
                project_name=names[project_id].name if project_id else "Internal", **_utilisation(group, everyone))
            for project_id, group in _group(entries, lambda e: e.project_id).items()
        ]
        work_types = [
            WorkTypeUtilisationOut(type=min(e.type.strip() for e in group), **_utilisation(group, everyone))
            for group in _group(entries, lambda e: _type_key(e.type)).values()
        ]
        return UtilisationOut(
            start=start, end=end, formula=FORMULA,
            total=UtilisationHoursOut(**_utilisation(entries, everyone)),
            departments=sorted(departments, key=lambda d: d.department_name),
            projects=sorted(projects, key=lambda p: (-p.approved_hours, p.project_name, p.project_code)),
            work_types=sorted(work_types, key=lambda t: (-t.approved_hours, t.type)),
        )

    # ---------- Export (US22) ----------

    def _export_rows(
        self, db: Session, actor_user_id: str, start: date, end: date, department_code: str | None, ctx: RequestContext
    ) -> tuple[UserSummaryDTO, list[ExportRow]]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_hr:
            self._deny(db, actor, ctx, "Only HR may export approved time and leave.")
        _check_period(start, end)

        people = {p.id: p for p in identity_contract.list_employees(db, department_code=department_code)}
        person = lambda user_id: (people[user_id].full_name, people[user_id].email, people[user_id].department_name)
        codes = {p.id: p.code for p in projects_contract.list_projects(db)}
        rows = [
            ExportRow(*person(e.user_id), e.day, "Overtime" if e.overtime else "Work", e.type,
                      codes[e.project_id] if e.project_id else "Internal", e.hours)
            for e in timesheets_contract.list_work_hours(db, start=start, end=end, user_ids=people) if e.approved
        ]
        # The same days as in the other views: a holiday replaces leave, and nothing counts after someone left. The
        # hours are those charged at the decision, because only they are split into paid and unpaid; they differ from
        # the other views once the person's weekly hours change.
        leave_days = {(user_id, d.day) for user_id, days in self._capacity_days(db, people.values(), start, end).items()
                      for d in days if not d.holiday}
        rows += [
            ExportRow(*person(o.user_id), o.day, "Leave", o.category, "",
                      o.paid_hours + o.unpaid_hours + o.paid_exception_hours,
                      o.paid_hours, o.unpaid_hours, o.paid_exception_hours)
            for o in leave_contract.list_approved_hours(db, user_ids=people, start=start, end=end)
            if (o.user_id, o.day) in leave_days
        ]
        return actor, sorted(rows, key=lambda r: astuple(r)[:7])

    def export_summary(
        self, db: Session, actor_user_id: str, start: date, end: date, department_code: str | None, ctx: RequestContext
    ) -> ExportSummaryOut:
        _, rows = self._export_rows(db, actor_user_id, start, end, department_code, ctx)
        by_record = lambda record: _sum(r.hours for r in rows if r.record == record)
        return ExportSummaryOut(
            start=start, end=end, department_code=department_code, time_zone=BUSINESS_TZ.key, row_count=len(rows),
            work_hours=by_record("Work"), overtime_hours=by_record("Overtime"), leave_hours=by_record("Leave"),
            paid_leave_hours=_sum(r.paid for r in rows), unpaid_leave_hours=_sum(r.unpaid for r in rows),
            paid_exception_hours=_sum(r.paid_exception for r in rows))

    def export_csv(
        self, db: Session, actor_user_id: str, start: date, end: date, department_code: str | None, ctx: RequestContext
    ) -> str:
        actor, rows = self._export_rows(db, actor_user_id, start, end, department_code, ctx)
        table = [
            ("Report", "Approved time and leave"),
            ("Period", f"{start} to {end}"),
            ("Department", department_code or "All"),
            ("Time zone", f"{BUSINESS_TZ.key} (all dates and times)"),
            ("Created", datetime.now(BUSINESS_TZ).isoformat(sep=" ", timespec="seconds")),
            (),
            EXPORT_COLUMNS,
            *((*astuple(r), "Approved") for r in rows),
        ]
        out = io.StringIO()
        csv.writer(out, quoting=csv.QUOTE_ALL).writerows([csv_cell(v) for v in row] for row in table)
        identity_contract.record_audit_log(
            db,
            event_type="report.exported",
            status="success",
            detail=f"Exported approved time and leave from {start} to {end}: {len(rows)} rows",
            actor_user_id=actor.id,
            actor_email=actor.email,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json={"start": str(start), "end": str(end), "department_code": department_code,
                           "row_count": len(rows)},
        )
        db.commit()
        return out.getvalue()


report_service = ReportService()
