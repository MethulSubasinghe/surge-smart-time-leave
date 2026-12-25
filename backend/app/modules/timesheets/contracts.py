"""
Public contract facade for modules/timesheets.

Other modules (reports) MUST import only from this module. leave never does (D1).
"""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.modules.timesheets.models import TimesheetStatus
from app.modules.timesheets.repository import timesheet_repo
from app.modules.timesheets.service import _counts, _is_overtime


@dataclass(frozen=True)
class WorkHoursDTO:
    """Hours of one person on one day, project and work type. Never a note, title or evidence."""

    user_id: str
    day: date
    project_id: str | None  # None = Internal
    type: str
    overtime: bool
    approved: bool  # final approval given; False = submitted and still waiting for a project manager or the final step
    hours: Decimal


@dataclass(frozen=True)
class SubmittedPlanDTO:
    """What the approvers compare for one project of a submitted sheet (US33)."""

    allocated_hours: Decimal
    variance_reason: str | None


class TimesheetsContract:
    def list_work_hours(
        self, db: Session, *, start: date, end: date, user_ids: Collection[str] | None = None,
        project_id: str | None = None,
    ) -> list[WorkHoursDTO]:
        """From submitted and approved sheets, start and end included. The caller must check who may see them."""
        hours: dict[tuple, Decimal] = defaultdict(Decimal)
        for user_id, status, ln in timesheet_repo.list_submitted_lines(
                db, start=start, end=end, user_ids=user_ids, project_id=project_id):
            if _counts(ln) and ln.hours:
                approved = status == TimesheetStatus.APPROVED.value
                hours[user_id, ln.day, ln.project_id, ln.type, _is_overtime(ln), approved] += ln.hours
        return [WorkHoursDTO(*key, hours=total) for key, total in hours.items()]

    def list_submitted_plans(
        self, db: Session, *, project_id: str, start: date, end: date
    ) -> dict[tuple[str, date], SubmittedPlanDTO]:
        """By (person, week start) in this period, only for submitted and approved sheets that had a plan then."""
        return {
            (user_id, week): SubmittedPlanDTO(allocated, reason or None)
            for user_id, week, allocated, reason in timesheet_repo.list_submitted_plans(
                db, project_id=project_id, start=start, end=end)
        }


timesheets_contract = TimesheetsContract()
