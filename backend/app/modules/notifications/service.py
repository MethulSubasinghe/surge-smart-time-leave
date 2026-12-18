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


def _on_access_requested(e: DomainEvent) -> None:
    it_staff = identity_contract.list_department_employees(e.db, "it")
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[u.id for u in it_staff],
        ref_type="access_request", ref_id=e.payload["access_request_id"],
        message=f"New access request on {_project_code(e.db, e.payload['project_id'])}.", link="access_requests",
    )


def _on_access_decided(e: DomainEvent) -> None:
    verdict = "approved" if e.name == "projects.access_granted" else "rejected"
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["requested_by_user_id"]],
        ref_type="access_request", ref_id=e.payload["access_request_id"],
        message=f"IT {verdict} your access request on {_project_code(e.db, e.payload['project_id'])}.",
        link="projects",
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
    """timesheets.approved / returned: tell the employee."""
    week = e.payload["week_start"]
    message = (
        f"Your timesheet for the week of {week} was approved."
        if e.name == "timesheets.approved"
        else f"Your timesheet for the week of {week} was returned: {e.payload['reason']}"
    )
    notification_service.notify(
        e.db, event=e.name, recipient_user_ids=[e.payload["user_id"]],
        ref_type="timesheet_approval", ref_id=e.payload["approval_id"], message=message, link="timesheet",
    )


_SUBSCRIBERS = {
    "projects.creation_requested": _on_project_creation_requested,
    "projects.access_requested": _on_access_requested,
    "projects.access_granted": _on_access_decided,
    "projects.access_rejected": _on_access_decided,
    "timesheets.submitted": _on_timesheet_awaiting,
    "timesheets.pm_approved": _on_timesheet_awaiting,
    "timesheets.approved": _on_timesheet_decided,
    "timesheets.returned": _on_timesheet_decided,
}
# Module import runs once per process, so these never double up (never subscribe in create_app()).
for _name, _handler in _SUBSCRIBERS.items():
    event_bus.subscribe(_name, _handler)
