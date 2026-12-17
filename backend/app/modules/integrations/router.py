from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.integrations.models import WorktoolProvider
from app.modules.integrations.schemas import (
    ConnectionTestResult,
    OrgConnectionOut,
    OrgConnectionPublicStatusOut,
    OrgConnectionUpsertRequest,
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
