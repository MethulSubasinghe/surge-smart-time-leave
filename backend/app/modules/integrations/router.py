from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.integrations.schemas import (
    EvidenceAssignRequest,
    EvidenceOut,
    EvidencePresenceOut,
)
from app.modules.integrations.service import integrations_service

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
