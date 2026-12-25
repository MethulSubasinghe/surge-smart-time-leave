from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.events import DomainEvent, event_bus
from app.modules.identity.contracts import identity_contract
from app.modules.notifications.models import Notification
from app.modules.notifications.repository import notification_repo
from app.modules.notifications.schemas import NotificationOut
from app.modules.projects.contracts import projects_contract


_MESSAGE_MAX = Notification.__table__.c.message.type.length


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class NotificationService:
    """Own notifications for the bell; created only by the event subscribers below."""

    def list_mine(self, db: Session, actor_user_id: str) -> list[NotificationOut]:
        rows = notification_repo.list_for_user(db, user_id=actor_user_id)
        return [NotificationOut.model_validate(n) for n in rows]

    def mark_read(self, db: Session, actor_user_id: str, notification_id: str) -> NotificationOut:
        row = notification_repo.get(db, notification_id)
        if row is None or row.recipient_user_id != actor_user_id:
            # Someone else's notification looks exactly like a missing one.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")
        if row.read_at is None:
            row.read_at = _utcnow()
            db.commit()
        return NotificationOut.model_validate(row)

    def notify(
        self,
        db: Session,
        *,
        event: str,
        recipient_user_ids: list[str],
        ref_type: str,
        ref_id: str,
        message: str,
        link: str,
    ) -> None:
        message = message[:_MESSAGE_MAX]  # a long return reason must not break the insert
        for user_id in dict.fromkeys(recipient_user_ids):
            if notification_repo.exists(db, event=event, recipient_user_id=user_id, ref_id=ref_id):
                continue  # replayed event
            notification_repo.add(db, Notification(
                recipient_user_id=user_id, event=event, ref_type=ref_type, ref_id=ref_id, message=message, link=link,
            ))
        try:
            db.commit()
        except IntegrityError:  # a concurrent replay inserted the same row first
            db.rollback()


notification_service = NotificationService()


# ---------- Event subscribers (registered once at import, never in create_app) ----------


def _project_code(db: Session, project_id: str) -> str:
    project = projects_contract.get_project_summary(db, project_id)
    return project.code if project else "a project"


def _on_project_creation_requested(e: DomainEvent) -> None:
    leaders = identity_contract.list_department_employees(e.db, "leadership")
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[u.id for u in leaders],
        ref_type="project", ref_id=e.payload["project_id"],
        message=f"Project {e.payload['code']} is awaiting your confirmation.", link="projects",
    )


def _on_project_reviewed(e: DomainEvent) -> None:
    """projects.project_approved / rejected: tell the sector manager who asked for it."""
    message = (
        f"Leadership confirmed project {e.payload['code']}; it is now active."
        if e.name == "projects.project_approved"
        else f"Leadership rejected project {e.payload['code']}: {e.payload['review_note']}"
    )
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["created_by_user_id"]],
        ref_type="project", ref_id=e.payload["project_id"], message=message, link="projects",
    )


def _resource(e: DomainEvent) -> str:
    return f"{e.payload['resource_kind']} '{e.payload['resource_ref']}'"


def _on_access_requested(e: DomainEvent) -> None:
    it_staff = identity_contract.list_department_employees(e.db, "it")
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[u.id for u in it_staff],
        ref_type="access_request", ref_id=e.payload["access_request_id"],
        message=f"New access request for {_resource(e)} on {_project_code(e.db, e.payload['project_id'])}.",
        link="access_requests",
    )


def _on_revokes_raised(e: DomainEvent) -> None:
    """projects.revokes_raised: one message for everything one change made due."""
    it_staff = identity_contract.list_department_employees(e.db, "it")
    count = e.payload["count"]
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[u.id for u in it_staff],
        ref_type="access_request", ref_id=e.payload["access_request_id"],
        message=f"{'1 access' if count == 1 else f'{count} accesses'} on {_project_code(e.db, e.payload['project_id'])} "
                "must be reviewed. Each request says what to do in the tool before you approve it.",
        link="access_requests",
    )


def _on_access_decided(e: DomainEvent) -> None:
    code = _project_code(e.db, e.payload["project_id"])
    message = (
        f"IT approved your access request for {_resource(e)} on {code}."
        if e.name == "projects.access_granted"
        else f"IT rejected your access request for {_resource(e)} on {code}: {e.payload['review_note']}"
    )
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["requested_by_user_id"]],
        ref_type="access_request", ref_id=e.payload["access_request_id"], message=message, link="projects",
    )


def _on_account_connect_needed(e: DomainEvent) -> None:
    tool = {"github": "GitHub", "jira": "Jira"}[e.payload["provider"]]
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["target_user_id"]],
        ref_type="access_request", ref_id=e.payload["access_request_id"],
        message=f"IT approved your access to {_resource(e)} on {_project_code(e.db, e.payload['project_id'])}. "
        f"Connect your {tool} account on your account page so your {tool} work is recognised.",
        link="account",
    )


def _on_timesheet_awaiting(e: DomainEvent) -> None:
    """timesheets.submitted / pm_approved: payload approvals maps each approver to their approval row."""
    employee = identity_contract.get_user_summary(e.db, e.payload["user_id"])
    name = employee.full_name if employee else "An employee"
    for approver_id, approval_id in e.payload["approvals"].items():
        notification_service.notify(
            e.db, event=e.name, recipient_user_ids=[approver_id],
            ref_type="timesheet_approval", ref_id=approval_id,
            message=f"{name}'s timesheet for the week of {e.payload['week_start']} is waiting for your approval.",
            link="approvals",
        )


def _on_timesheet_decided(e: DomainEvent) -> None:
    """timesheets.approved / returned / reopened: tell the employee."""
    week = e.payload["week_start"]
    message = {
        "timesheets.approved": f"Your timesheet for the week of {week} was approved.",
        "timesheets.returned": f"Your timesheet for the week of {week} was returned: {e.payload.get('reason')}",
        "timesheets.reopened": f"Your approved timesheet for the week of {week} was reopened: {e.payload.get('reason')}",
    }[e.name]
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["user_id"]],
        ref_type="timesheet_approval", ref_id=e.payload["approval_id"], message=message, link="timesheet",
    )


def _leave_dates(e: DomainEvent) -> str:
    start, end = e.payload["start_date"], e.payload["end_date"]
    return f"on {start}" if start == end else f"from {start} to {end}"


# Leave messages never carry a reason or the type of leave (US11).
def _on_leave_awaiting(e: DomainEvent) -> None:
    """
    leave.requested / signoff_requested / signoff_cancelled / cancellation_requested: tell the people who can act
    now. ref_id is the paid exception or the cancellation for the last three, so a second round notifies again.
    """
    who = f"{e.payload['user_name']}'s leave request {_leave_dates(e)}"
    message = {
        "leave.requested": f"{who} is waiting for your decision.",
        "leave.signoff_requested": f"{who} needs your sign-off to keep {e.payload.get('hours', 0):g}h paid.",
        "leave.cancellation_requested": f"{e.payload['user_name']} asks to cancel approved leave {_leave_dates(e)}.",
        "leave.signoff_cancelled": f"Nobody can sign off {who} any more. Please decide it again.",
    }[e.name]
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=e.payload["recipient_ids"],
        ref_type={"leave.requested": "leave_request", "leave.cancellation_requested": "leave_cancellation"}.get(
            e.name, "leave_paid_exception"),
        ref_id=e.payload["ref_id"], message=message, link="approvals",
    )


def _on_leave_decided(e: DomainEvent) -> None:
    """leave.approved / rejected: tell the employee."""
    decision = e.name.removeprefix("leave.")
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["user_id"]],
        ref_type="leave_request", ref_id=e.payload["request_id"],
        message=f"Your leave request {_leave_dates(e)} was {decision}. Open Leave for the details.", link="leave",
    )


def _on_leave_cancellation_decided(e: DomainEvent) -> None:
    """leave.cancelled / cancellation_refused: tell the employee, once per round."""
    result = ("was cancelled" if e.name == "leave.cancelled"
              else "was not cancelled and is still approved. Open Leave for the details")
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["user_id"]],
        ref_type="leave_cancellation", ref_id=e.payload["ref_id"],
        message=f"Your leave {_leave_dates(e)} {result}.", link="leave",
    )


def _on_leave_hours_freed(e: DomainEvent) -> None:
    """leave.hours_freed: an agreed cancellation, one message per project manager who planned hours."""
    for manager_id, weeks in e.payload["weeks_by_manager"].items():
        hours = "; ".join(f"week of {w['week_start']}, {w['hours']:g}h more for work" for w in weeks)
        notification_service.notify(
            e.db, event=e.name, recipient_user_ids=[manager_id],
            ref_type="leave_request", ref_id=e.payload["request_id"],
            message=f"{e.payload['user_name']}'s hours changed: {hours}.", link="planning",
        )


def _on_leave_corrected(e: DomainEvent) -> None:
    """
    timesheets.leave_corrected: the employee, and with hours only the project managers of returned sheets and
    those who planned hours in an open week. One message per person.
    """
    p = e.payload
    message = {
        "cancel": f"HR cancelled your leave {_leave_dates(e)}.",
        "remove_days": f"HR removed {', '.join(p['removed_days'])} from your leave {_leave_dates(e)}.",
        "return_sheets": f"Your leave {_leave_dates(e)} is missing from a timesheet you submitted.",
    }[p["action"]]
    if p["returned_weeks"]:  # first, because a long list of removed days can be cut off
        message = f"Check and submit again your timesheet for the week of {', '.join(p['returned_weeks'])}. {message}"
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[p["user_id"]], ref_type="leave_correction",
        ref_id=p["correction_id"], message=message, link="timesheet" if p["returned_weeks"] else "leave",
    )
    for manager_id, weeks in p["weeks_by_manager"].items():
        def hours(returned: bool) -> str:
            return "; ".join(
                f"week of {w['week_start']}, {abs(w['work_hours_change']):g}h "
                f"{'more' if w['work_hours_change'] > 0 else 'less'} for work" for w in weeks if w["returned"] is returned)

        parts = []
        if hours(True):
            parts.append(f"HR returned {p['user_name']}'s timesheet for a correction: {hours(True)}. "
                         "It needs your approval again once it is resubmitted.")
        if hours(False):
            parts.append(f"{p['user_name']}'s hours changed: {hours(False)}.")
        notification_service.notify(
            e.db, event=e.name, recipient_user_ids=[manager_id], ref_type="leave_correction",
            ref_id=p["correction_id"], message=" ".join(parts), link="approvals" if hours(True) else "planning",
        )


def _on_leave_shortfall(e: DomainEvent) -> None:
    """leave.allocation_shortfall: one message per project manager, with hours only."""
    for manager_id, weeks in e.payload["weeks_by_manager"].items():
        hours = "; ".join(f"week of {w['week_start']}: {w['available']:g}h left, {w['short']:g}h short" for w in weeks)
        notification_service.notify(
            e.db, event=e.name, recipient_user_ids=[manager_id],
            ref_type="leave_request", ref_id=e.payload["request_id"],
            message=f"{e.payload['user_name']} has fewer hours than planned. {hours}.", link="planning",
        )


def _on_leave_correction_needed(e: DomainEvent) -> None:
    """timesheets.leave_correction_needed: HR managers, or other HR staff when it is the HR manager's own leave."""
    hr = [u for u in identity_contract.list_department_employees(e.db, "hr") if u.id != e.payload["user_id"]]
    weeks = "; ".join(f"week of {w['week_start']}: {w['hours']:g}h" for w in e.payload["weeks"])
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[u.id for u in hr if u.is_hr_manager] or [u.id for u in hr],
        ref_type="leave_request", ref_id=e.payload["request_id"],
        message=f"{e.payload['user_name']}'s leave was approved after the timesheet was submitted. "
                f"A correction is needed. {weeks[0].upper()}{weeks[1:]}.",
        link="leave",
    )


_SUBSCRIBERS = {
    "projects.creation_requested": _on_project_creation_requested,
    "projects.project_approved": _on_project_reviewed,
    "projects.project_rejected": _on_project_reviewed,
    "projects.access_requested": _on_access_requested,
    "projects.revokes_raised": _on_revokes_raised,
    "projects.access_granted": _on_access_decided,
    "projects.access_rejected": _on_access_decided,
    "projects.account_connect_needed": _on_account_connect_needed,
    "timesheets.submitted": _on_timesheet_awaiting,
    "timesheets.pm_approved": _on_timesheet_awaiting,
    "timesheets.approved": _on_timesheet_decided,
    "timesheets.returned": _on_timesheet_decided,
    "timesheets.reopened": _on_timesheet_decided,
    "timesheets.leave_correction_needed": _on_leave_correction_needed,
    "timesheets.leave_corrected": _on_leave_corrected,
    "leave.requested": _on_leave_awaiting,
    "leave.signoff_requested": _on_leave_awaiting,
    "leave.signoff_cancelled": _on_leave_awaiting,
    "leave.cancellation_requested": _on_leave_awaiting,
    "leave.cancelled": _on_leave_cancellation_decided,
    "leave.cancellation_refused": _on_leave_cancellation_decided,
    "leave.approved": _on_leave_decided,
    "leave.rejected": _on_leave_decided,
    "leave.allocation_shortfall": _on_leave_shortfall,
    "leave.hours_freed": _on_leave_hours_freed,
}
# Module import runs once per process, so these never double up (never subscribe in create_app()).
for _name, _handler in _SUBSCRIBERS.items():
    event_bus.subscribe(_name, _handler)
