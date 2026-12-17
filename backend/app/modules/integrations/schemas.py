from datetime import date, datetime

from pydantic import BaseModel, Field, model_validator

from app.modules.integrations.models import EvidenceEventType, EvidenceSource, MatchStatus


class EvidenceOut(BaseModel):
    """Employee's own evidence: includes the private detail."""

    id: str
    source: EvidenceSource
    event_type: EvidenceEventType
    external_actor: str
    resource_ref: str
    occurred_at: datetime
    ends_at: datetime | None
    response: str | None
    status_from: str | None
    status_to: str | None
    detail: str
    project_id: str | None
    match_status: MatchStatus


class EvidenceAssignRequest(BaseModel):
    project_id: str | None = Field(default=None, min_length=1, max_length=36)
    dismiss: bool = False

    @model_validator(mode="after")
    def _exactly_one(self):
        if (self.project_id is None) == (not self.dismiss):
            raise ValueError("Send either project_id or dismiss=true, not both or neither.")
        return self


class CalendarImportOut(BaseModel):
    """Per-event outcome counts of one .ics import (employee's own; no titles)."""

    imported: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_cancelled: int = 0
    skipped_all_day: int = 0
    skipped_declined: int = 0
    skipped_not_invited: int = 0
    skipped_no_end: int = 0
    skipped_invalid: int = 0


# Manager-safe schemas: deliberately no detail, actor, resource or count fields.


class DayPresenceOut(BaseModel):
    day: date
    has_evidence: bool


class ProjectPresenceOut(BaseModel):
    project_id: str
    project_code: str
    days: list[DayPresenceOut]


class EvidencePresenceOut(BaseModel):
    user_id: str
    week_start: date
    projects: list[ProjectPresenceOut]
