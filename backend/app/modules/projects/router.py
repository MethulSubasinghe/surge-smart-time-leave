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
    ProjectMemberCreateRequest,
    ProjectMemberOut,
    ProjectOut,
    ProjectReviewRequest,
    ResourceAccessRequestCreate,
    ResourceAccessRequestOut,
    ResourceAccessReviewRequest,
    ResourceAccessRevokeRequest,
    SectorEmployeeOptionOut,
)
from app.modules.projects.service import project_service

router = APIRouter(tags=["Projects, Staffing & Resource Access"])


# ---------- Static sub-routes MUST precede /api/projects/{project_id} ----------


@router.get("/api/projects/sector-pms", response_model=list[ProjectManagerOptionOut])
def list_sector_pms(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_sector_pms(db, actor.id, ctx)


@router.get("/api/projects/sector-employees", response_model=list[SectorEmployeeOptionOut])
def list_sector_employees(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_sector_employees(db, actor.id, ctx)


@router.get("/api/projects/my-assignments", response_model=list[ProjectOut])
def list_my_assigned_projects(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return project_service.list_my_assigned_projects(db, actor.id)


@router.get("/api/projects/resource-requests", response_model=list[ResourceAccessRequestOut])
def list_resource_access_requests(
    project_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    provider: str | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_resource_access_requests(
        db,
        actor.id,
        ctx,
        project_id=project_id,
        status_filter=status_filter,
        provider=provider,
    )


@router.delete(
    "/api/projects/resource-requests/{request_id}", response_model=ResourceAccessRequestOut
)
def cancel_resource_access_request(
    request_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.cancel_resource_access_request(db, actor.id, request_id, ctx)


@router.post(
    "/api/projects/resource-requests/{request_id}/review", response_model=ResourceAccessRequestOut
)
def review_resource_access_request(
    request_id: str,
    payload: ResourceAccessReviewRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.review_resource_access_request(db, actor.id, request_id, payload, ctx)


@router.post(
    "/api/projects/resource-requests/{request_id}/revoke", response_model=ResourceAccessRequestOut
)
def revoke_resource_access(
    request_id: str,
    payload: ResourceAccessRevokeRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.revoke_resource_access(db, actor.id, request_id, payload, ctx)


# ---------- Core Project Governance Routes ----------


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


# ---------- Project Staffing & Resource Access per Project ----------


@router.get("/api/projects/{project_id}/members", response_model=list[ProjectMemberOut])
def list_project_members(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_project_members(db, actor.id, project_id, ctx)


@router.post(
    "/api/projects/{project_id}/members",
    response_model=ProjectMemberOut,
    status_code=status.HTTP_201_CREATED,
)
def assign_employee_to_project(
    project_id: str,
    payload: ProjectMemberCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.assign_employee_to_project(db, actor.id, project_id, payload, ctx)


@router.delete("/api/projects/{project_id}/members/{member_id}")
def remove_employee_from_project(
    project_id: str,
    member_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.remove_employee_from_project(db, actor.id, project_id, member_id, ctx)


@router.post(
    "/api/projects/{project_id}/resource-requests",
    response_model=ResourceAccessRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def request_project_resource_access(
    project_id: str,
    payload: ResourceAccessRequestCreate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.request_resource_access(db, actor.id, project_id, payload, ctx)
