"""
Public contract facade for modules/integrations.

Downstream modules (timesheets) MUST import only from this module. `detail` (commit message,
issue or meeting title) is deliberately left out: it is private to the employee.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.modules.integrations.models import ActivityLog, EvidenceSource
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.service import integrations_service

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EvidenceDTO:
    id: str
    source: str
    event_type: str
    project_id: str | None
    occurred_at: datetime  # UTC
    ends_at: datetime | None
    response: str | None
    match_status: str
    status_from: str | None
    status_to: str | None
    issue_key: str  # Jira only, from external_event_id "jira:<KEY>:<id>[:assignee|:from|:to]"; "" otherwise
    resource_ref: str
    role: str | None  # Jira only: actor | assignee | both


def _utc(dt: datetime | None) -> datetime | None:
    # SQLite hands back naive datetimes; they are stored as UTC.
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def _evidence(row: ActivityLog) -> EvidenceDTO:
    parts = row.external_event_id.split(":", 2)
    issue_key = parts[1] if row.source == EvidenceSource.JIRA.value and len(parts) == 3 else ""
    return EvidenceDTO(
        id=row.id,
        source=row.source,
        event_type=row.event_type,
        project_id=row.project_id,
        occurred_at=_utc(row.occurred_at),
        ends_at=_utc(row.ends_at),
        response=row.response,
        match_status=row.match_status,
        status_from=row.status_from,
        status_to=row.status_to,
        issue_key=issue_key,
        resource_ref=row.resource_ref,
        role=row.role,
    )


class IntegrationsContract:
    def list_evidence_for_user(
        self, db: Session, *, user_id: str, start_utc: datetime, end_utc: datetime
    ) -> list[EvidenceDTO]:
        """All of the user's evidence with start_utc <= occurred_at < end_utc, any match status."""
        rows = integrations_repo.list_user_activity(db, user_id=user_id, start=start_utc, end=end_utc)
        return [_evidence(r) for r in rows]

    def sync_live_calendar_if_due(self, db: Session, *, user_id: str) -> None:
        """
        Read the person's connected Google Calendar, and bring their approved leave there up to date (US24), if the
        last try is 15 minutes old. Never raises and takes at most about 5 seconds for both. It commits, so call it before anything is locked or changed in this session.
        """
        try:
            integrations_service.sync_google_calendar(db, user_id, auto=True)
        except Exception as exc:
            db.rollback()
            logger.error("live calendar sync failed: %s", type(exc).__name__)  # no message: it may quote a title


integrations_contract = IntegrationsContract()
