from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.projects.schemas import (
    ProjectAssignPMRequest,
    ProjectCreateRequest,
    ProjectManagerOptionOut,
    ProjectOut,
    ProjectReviewRequest,
)
from app.modules.projects.service import project_service

router = APIRouter(tags=["Projects & Leadership Governance"])


@router.get("/api/projects/sector-pms", response_model=list[ProjectManagerOptionOut])
def list_sector_pms(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_sector_pms(db, actor.id, ctx)


@router.get("/api/projects", response_model=list[ProjectOut])
def list_projects(
    department_code: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_projects(
        db,
        actor.id,
        ctx,
        department_code=department_code,
        status_filter=status_filter,
        search=search,
    )


@router.get("/api/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.get_project(db, actor.id, project_id, ctx)


@router.post("/api/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project_request(
    payload: ProjectCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.create_project_request(db, actor.id, payload, ctx)


@router.post("/api/projects/{project_id}/review", response_model=ProjectOut)
def review_project(
    project_id: str,
    payload: ProjectReviewRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.review_project(db, actor.id, project_id, payload, ctx)


@router.patch("/api/projects/{project_id}/pm", response_model=ProjectOut)
def reassign_project_manager(
    project_id: str,
    payload: ProjectAssignPMRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.reassign_project_manager(db, actor.id, project_id, payload, ctx)


@router.delete("/api/projects/{project_id}", response_model=ProjectOut)
def cancel_project_request(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.cancel_project_request(db, actor.id, project_id, ctx)
