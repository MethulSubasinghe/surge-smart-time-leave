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
