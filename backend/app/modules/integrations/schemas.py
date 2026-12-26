from datetime import date, datetime

from pydantic import BaseModel, Field, computed_field, model_validator

from app.modules.integrations.models import (
    EvidenceEventType,
    EvidenceSource,
    LeaveEventStatus,
    MatchStatus,
    RecoveryAction,
    SyncErrorCode,
)


class EvidenceOut(BaseModel):
    """Employee's own evidence: includes the private detail."""

    id: str
    external_event_id: str
    source: EvidenceSource
    event_type: EvidenceEventType
    external_actor: str
    resource_ref: str
    occurred_at: datetime
    ends_at: datetime | None
    response: str | None
    status_from: str | None
    status_to: str | None
    role: str | None  # Jira only: actor | assignee | both
    detail: str
    project_id: str | None
    match_status: MatchStatus

    @computed_field
    @property
    def is_demo(self) -> bool:
        # The replay gives commit / Jira ids and fixture UIDs a "demo-" segment ("repo:demo-<hex>").
        # Matching ":demo-" keeps a real repo such as "acme/demo-app" from being labelled demo.
        # shortcut: replayed PR / review rows (int ids) are not labelled; add a source marker if the demo shows them.
        return ":demo-" in self.external_event_id


class EvidenceAssignRequest(BaseModel):
    project_id: str | None = Field(default=None, min_length=1, max_length=36)
    dismiss: bool = False
    internal: bool = False

    @model_validator(mode="after")
    def _exactly_one(self):
        if [self.project_id is not None, self.dismiss, self.internal].count(True) != 1:
            raise ValueError("Send exactly one of project_id, dismiss=true or internal=true.")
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


class CalendarSyncOut(CalendarImportOut):
    """The same counts for one sync of the live calendar; `updated` includes meetings withdrawn in Google."""

    skipped_outside_period: int = 0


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


class DiscardedCountOut(BaseModel):
    """Events from tool accounts nobody recorded, per day and source (IT only; nothing else is kept)."""

    day: date
    source: EvidenceSource
    count: int


class LeaveInCalendarOut(BaseModel):
    """One leave request in the person's calendar (US24); the worst status of its entries."""

    leave_request_id: str
    status: LeaveEventStatus


class CalendarLeaveOut(BaseModel):
    """Approved leave in the person's Google Calendar (US24): for the person only."""

    enabled: bool
    last_sync_at: datetime | None  # last time the calendar was brought up to date
    last_attempt_at: datetime | None
    last_error_code: SyncErrorCode | None
    recovery_action: RecoveryAction | None
    # Leave that is not over, and older leave with something left to do. Leave that was cancelled, or any leave
    # while enabled is false, is listed until its entries are removed.
    requests: list[LeaveInCalendarOut]


class LiveCalendarOut(BaseModel):
    """The person's live Google Calendar (US34). Nothing here comes from Google itself."""

    available: bool  # the server has Google credentials
    connected: bool
    connected_at: datetime | None
    last_sync_at: datetime | None  # last successful sync
    last_attempt_at: datetime | None
    last_error_code: SyncErrorCode | None
    recovery_action: RecoveryAction | None
    # First and last day that is read: four weeks before the current Saturday-Friday week, and that week.
    period_start: date
    period_end: date
    leave: CalendarLeaveOut


class SourceInfoOut(BaseModel):
    """The employee's own view of one evidence source (US15-01) and its health (US19)."""

    source: EvidenceSource
    enabled: bool
    fields_collected: list[str]
    purpose: str
    # Calendar file: last successful import. GitHub / Jira push to us: last activity received and kept, so an old
    # or missing time is information, not an error.
    last_import_at: datetime | None
    last_attempt_at: datetime | None = None  # calendar only: later than last_import_at when the last import failed
    last_error_code: SyncErrorCode | None = None  # None = the last import worked
    recovery_action: RecoveryAction | None = None  # None = nothing to do
    has_demo_data: bool
    # "Connect GitHub / Jira" (always false / None for the calendar, which is imported, not connected)
    connect_available: bool = False  # the server has OAuth credentials for this tool
    connected: bool = False
    handle: str | None = None  # the person's own linked login / account ID
    live_calendar: LiveCalendarOut | None = None  # calendar only; the fields above are about the .ics file


class ConnectStartOut(BaseModel):
    authorize_url: str
