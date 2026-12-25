"""
Public contract facade for modules/leave.

Other modules (timesheets, reports) MUST import only from this module. leave itself never
imports timesheets.
"""

from datetime import date

from sqlalchemy.orm import Session

from app.modules.identity.contracts import identity_contract
from app.modules.leave.calculation import LeaveDay, calculate_leave
from app.modules.leave.models import LeavePart
from app.modules.leave.repository import leave_repo
from app.modules.leave.service import LeaveBalance, leave_service

__all__ = ["LeaveBalance", "LeaveContract", "LeaveDay", "LeavePart", "calculate_leave", "leave_contract"]


class LeaveContract:
    def list_holidays(self, db: Session, *, start: date, end: date) -> dict[date, str]:
        """Holiday names by date, start and end included."""
        return {h.day: h.name for h in leave_repo.list_holidays(db, start=start, end=end)}

    def get_balances(self, db: Session, *, user_id: str, year: int) -> list[LeaveBalance]:
        """The caller must check who may see them. Empty for an unknown person."""
        person = identity_contract.get_user_summary(db, user_id)
        return leave_service.calculate_balances(db, person, year) if person else []


leave_contract = LeaveContract()
