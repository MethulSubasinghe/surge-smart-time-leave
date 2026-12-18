from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.modules.integrations.models import ConnectionStatus, WorktoolProvider


class OrgConnectionUpsertRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    base_url: str = Field(default="", max_length=255)
    organization_name: str = Field(default="", max_length=160)
    account_email: str = Field(default="", max_length=255)
    auth_mode: str = Field(default="api_token", pattern="^(api_token|oauth2|service_account)$")
    api_token: str | None = Field(default=None, max_length=2000)
    secondary_secret: str | None = Field(default=None, max_length=2000)
    default_project_key: str = Field(default="", max_length=40)
    calendar_filter_keyword: str = Field(default="surge", max_length=80)


class OrgConnectionOut(BaseModel):
    provider: WorktoolProvider
    display_name: str
    status: ConnectionStatus
    base_url: str
    organization_name: str
    account_email: str
    auth_mode: str
    has_secret: bool
    secret_hint: str
    has_secondary_secret: bool
    secondary_secret_hint: str
    config_json: dict[str, Any] = Field(default_factory=dict)
    connected_by_user_id: str | None = None
    connected_by_name: str | None = None
    last_tested_at: datetime | None = None
    last_test_status: str
    last_test_message: str
    updated_at: datetime | None = None


class OrgConnectionPublicStatusOut(BaseModel):
    provider: WorktoolProvider
    display_name: str
    status: ConnectionStatus
    target_label: str
    discovered_resources: list[str] = Field(default_factory=list)


class ConnectionTestResult(BaseModel):
    provider: WorktoolProvider
    reachable: bool
    status: ConnectionStatus
    message: str
    discovered_resources: list[str] = Field(default_factory=list)
    tested_at: datetime


class UserCalendarConnectionOut(BaseModel):
    provider: WorktoolProvider
    display_name: str
    oauth_configured: bool
    status: ConnectionStatus
    account_email: str = ""
    filter_keyword: str = "surge"
    surge_calendar_found: bool = False
    surge_calendar_name: str = ""
    last_synced_at: datetime | None = None
    last_sync_message: str = ""


class CalendarConnectUrlOut(BaseModel):
    provider: WorktoolProvider
    authorization_url: str


class RawActivityLogOut(BaseModel):
    provider: str
    external_id: str
    title: str
    project_hint: str = ""
    activity_date: str
    started_at: datetime
    ended_at: datetime | None = None
    duration_minutes: int | None = None
    url: str = ""


class ActivityPreviewOut(BaseModel):
    start_date: str
    end_date: str
    suggestions_enabled: bool
    enabled_sources: list[str] = Field(default_factory=list)
    logs: list[RawActivityLogOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
