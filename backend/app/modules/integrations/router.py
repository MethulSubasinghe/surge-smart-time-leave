from datetime import date

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decode_access_token
from app.modules.identity.models import User
from app.modules.identity.router import bearer_scheme, get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.integrations import connect
from app.modules.integrations.schemas import (
    CalendarImportOut,
    CalendarSyncOut,
    ConnectStartOut,
    DiscardedCountOut,
    EvidenceAssignRequest,
    EvidenceOut,
    EvidencePresenceOut,
    SourceInfoOut,
)
from app.modules.integrations.service import CALENDAR_MAX_BYTES, integrations_service

router = APIRouter(tags=["Integrations & Evidence"])


# ---------- Webhooks: raw body only, the service verifies the signature before parsing ----------


@router.post("/api/integrations/github")
async def github_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    return await run_in_threadpool(
        integrations_service.ingest_github, db, raw=raw, headers=request.headers
    )


@router.post("/api/integrations/jira")
async def jira_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    return await run_in_threadpool(
        integrations_service.ingest_jira, db, raw=raw, headers=request.headers
    )


# ---------- Employee calendar import (.ics bytes; the service parses them) ----------


@router.post("/api/integrations/calendar/import", response_model=CalendarImportOut)
async def import_calendar(
    file: UploadFile = File(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = await file.read(CALENDAR_MAX_BYTES + 1)  # one byte past the limit is enough to refuse
    return await run_in_threadpool(integrations_service.import_calendar, db, actor.id, data)


# ---------- Employee's live Google Calendar (US34); connecting is the OAuth flow below ----------


@router.post("/api/integrations/google/sync", response_model=CalendarSyncOut)
def sync_google_calendar(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return integrations_service.sync_google_calendar(db, actor.id)


@router.delete("/api/integrations/google/connection", response_model=list[SourceInfoOut])
def disconnect_google_calendar(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.disconnect_google_calendar(db, actor.id, ctx)


@router.delete("/api/integrations/google/leave-events", response_model=list[SourceInfoOut])
def switch_off_leave_events(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    # Turning it on needs Google's consent: POST /api/integrations/google/connect?leave_events=true
    return integrations_service.switch_off_leave_events(db, actor.id, ctx)


# ---------- Employee evidence (own rows, with detail) ----------


@router.get("/api/integrations/evidence", response_model=list[EvidenceOut])
def list_my_evidence(
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return integrations_service.list_my_evidence(db, actor.id, week_start)


@router.post("/api/integrations/evidence/{activity_id}/assign", response_model=EvidenceOut)
def assign_evidence(
    activity_id: str,
    payload: EvidenceAssignRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.assign_evidence(db, actor.id, activity_id, payload, ctx)


@router.get("/api/integrations/sources/me", response_model=list[SourceInfoOut])
def list_my_sources(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return integrations_service.list_my_sources(db, actor.id)


# ---------- Employee connects their own GitHub / Jira account or Google Calendar (OAuth) ----------


@router.post("/api/integrations/{provider}/connect", response_model=ConnectStartOut)
def start_connect(
    provider: str,
    response: Response,
    leave_events: bool = Query(default=False),  # google only: also put approved leave in the calendar (US24)
    actor: User = Depends(get_current_user),
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    # POST + cookie: the browser then navigates to authorize_url, and a navigation cannot carry the bearer header.
    # get_current_user has already validated the token; its sid ties the cookie to this login session.
    session_id = decode_access_token(credentials.credentials)["sid"]
    authorize_url, token = connect.start(db, actor.id, session_id, provider, leave_events=leave_events)
    response.set_cookie(
        key=connect.cookie_name(provider),
        value=token,
        max_age=connect.COOKIE_MAX_AGE,
        path=connect.COOKIE_PATH,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
    )
    return ConnectStartOut(authorize_url=authorize_url)


@router.get("/api/integrations/{provider}/connect/callback", include_in_schema=False)
def connect_callback(
    provider: str,
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    cookie = connect.cookie_name(provider)
    target = connect.finish(
        db, provider, request.cookies.get(cookie), code=code, state=state, error=error, ctx=ctx
    )
    response = RedirectResponse(target, status_code=303)
    # Single use, whatever the outcome.
    response.delete_cookie(cookie, path=connect.COOKIE_PATH, secure=get_settings().cookie_secure, httponly=True, samesite="lax")
    return response


# ---------- IT: unknown tool accounts (daily counts only) ----------


@router.get("/api/integrations/unknown-accounts", response_model=list[DiscardedCountOut])
def list_unknown_account_counts(
    since: date | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.list_unknown_account_counts(db, actor.id, since, ctx)


# ---------- Manager-safe presence (no detail, no counts) ----------


@router.get("/api/integrations/evidence-presence", response_model=EvidencePresenceOut)
def evidence_presence(
    user_id: str = Query(..., min_length=1, max_length=36),
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return integrations_service.evidence_presence(db, actor.id, user_id, week_start, ctx)
