from datetime import date
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.integrations.models import WorktoolProvider
from app.modules.integrations.schemas import (
    ActivityPreviewOut,
    CalendarConnectUrlOut,
    ConnectionTestResult,
    OrgConnectionOut,
    OrgConnectionPublicStatusOut,
    OrgConnectionUpsertRequest,
    UserCalendarConnectionOut,
)
from app.modules.integrations.service import integrations_service

router = APIRouter(tags=["IT Worktool Integrations"])


@router.get("/api/integrations/org/status", response_model=list[OrgConnectionPublicStatusOut])
def list_public_worktool_status(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.list_public_status(db, actor.id)


@router.get("/api/integrations/org", response_model=list[OrgConnectionOut])
def list_it_worktool_connections(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.list_it_connections(db, actor.id, ctx)


@router.put("/api/integrations/org/{provider}", response_model=OrgConnectionOut)
def configure_worktool_connection(
    provider: WorktoolProvider,
    payload: OrgConnectionUpsertRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.upsert_connection(db, actor.id, provider, payload, ctx)


@router.post("/api/integrations/org/{provider}/test", response_model=ConnectionTestResult)
def test_worktool_connection(
    provider: WorktoolProvider,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.test_connection(db, actor.id, provider, ctx)


@router.delete("/api/integrations/org/{provider}", response_model=OrgConnectionOut)
def disconnect_worktool_connection(
    provider: WorktoolProvider,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.disconnect_connection(db, actor.id, provider, ctx)


# ---------- Per-Employee Work Calendars ('Surge' Calendar / Group) ----------


@router.get("/api/integrations/calendars/me", response_model=list[UserCalendarConnectionOut])
def list_my_calendars(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.list_my_calendars(db, actor.id)


@router.get(
    "/api/integrations/calendars/google/callback",
    include_in_schema=False,
)
def google_calendar_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    frontend = get_settings().frontend_url.rstrip("/")
    try:
        res = integrations_service.handle_calendar_callback(
            db,
            provider=WorktoolProvider.GOOGLE_CALENDAR,
            code=code,
            state=state,
            oauth_error=error,
            ctx=ctx,
        )
        qs = urlencode(
            {
                "calendar_connected": "google_calendar",
                "calendar_msg": res.last_sync_message,
            }
        )
        return RedirectResponse(url=f"{frontend}/?{qs}", status_code=302)
    except HTTPException as exc:
        qs = urlencode({"calendar_error": str(exc.detail)})
        return RedirectResponse(url=f"{frontend}/?{qs}", status_code=302)


@router.get(
    "/api/integrations/calendars/{provider}/connect",
    response_model=CalendarConnectUrlOut,
)
def start_calendar_connect(
    provider: WorktoolProvider,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.start_calendar_connect(db, actor.id, provider)


@router.post(
    "/api/integrations/calendars/{provider}/verify",
    response_model=UserCalendarConnectionOut,
)
def verify_my_calendar(
    provider: WorktoolProvider,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.verify_my_calendar(db, actor.id, provider)


@router.delete(
    "/api/integrations/calendars/{provider}",
    response_model=UserCalendarConnectionOut,
)
def disconnect_my_calendar(
    provider: WorktoolProvider,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.disconnect_my_calendar(db, actor.id, provider, ctx)


@router.get("/api/integrations/activity-preview", response_model=ActivityPreviewOut)
def preview_my_activity_logs(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.preview_my_activity_logs(
        db, actor.id, start_date=start_date, end_date=end_date
    )
