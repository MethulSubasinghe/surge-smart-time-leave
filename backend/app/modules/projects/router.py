from datetime import date

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.projects.models import AccessRequestStatus
from app.modules.projects.schemas import (
    AccessRequestCreateRequest,
    AccessRequestOut,
    AccessRequestReviewRequest,
    AllocationSetRequest,
    ExternalIdentityOut,
    ExternalIdentityUpdateRequest,
    MemberAddRequest,
    MembershipOut,
    MyAllocationOut,
    ProjectAllocationsOut,
    ProjectAssignPMRequest,
    ProjectBriefOut,
    ProjectCloseRequest,
    ProjectCreateRequest,
    ProjectManagerOptionOut,
    ProjectOut,
    ProjectReviewRequest,
    ResourceOut,
    ResourceRegisterRequest,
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


# Declared before /api/projects/{project_id} so "mine" is not read as an id.
@router.get("/api/projects/mine", response_model=list[ProjectBriefOut])
def list_my_projects(
    on_date: date | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_my_projects(db, actor.id, ctx, on_date=on_date)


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


# ---------- Project Members (Sector Manager) ----------


@router.get("/api/projects/{project_id}/members", response_model=list[MembershipOut])
def list_project_members(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_members(db, actor.id, project_id, ctx)


@router.post(
    "/api/projects/{project_id}/members",
    response_model=MembershipOut,
    status_code=status.HTTP_201_CREATED,
)
def add_project_member(
    project_id: str,
    payload: MemberAddRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.add_member(db, actor.id, project_id, payload, ctx)


@router.delete("/api/projects/{project_id}/members/{membership_id}", response_model=MembershipOut)
def remove_project_member(
    project_id: str,
    membership_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.remove_member(db, actor.id, project_id, membership_id, ctx)


# ---------- Weekly Allocations (Project Manager sets) ----------


@router.get("/api/projects/{project_id}/allocations", response_model=ProjectAllocationsOut)
def list_project_allocations(
    project_id: str,
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_project_allocations(db, actor.id, project_id, week_start, ctx)


@router.put("/api/projects/{project_id}/allocations", response_model=ProjectAllocationsOut)
def set_project_allocations(
    project_id: str,
    payload: list[AllocationSetRequest],
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.set_allocations(db, actor.id, project_id, week_start, payload, ctx)


@router.get("/api/me/allocations", response_model=list[MyAllocationOut])
def list_my_allocations(
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return project_service.list_my_allocations(db, actor.id, week_start)


# ---------- Project Resources (Project Manager) ----------


@router.get("/api/projects/{project_id}/resources", response_model=list[ResourceOut])
def list_project_resources(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_resources(db, actor.id, project_id, ctx)


@router.post(
    "/api/projects/{project_id}/resources",
    response_model=ResourceOut,
    status_code=status.HTTP_201_CREATED,
)
def register_project_resource(
    project_id: str,
    payload: ResourceRegisterRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.register_resource(db, actor.id, project_id, payload, ctx)


@router.post(
    "/api/projects/{project_id}/resources/{resource_id}/retire", response_model=ResourceOut
)
def retire_project_resource(
    project_id: str,
    resource_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.retire_resource(db, actor.id, project_id, resource_id, ctx)


# ---------- Access Requests (PM requests, IT reviews) ----------


@router.get("/api/projects/{project_id}/access-requests", response_model=list[AccessRequestOut])
def list_project_access_requests(
    project_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_project_access_requests(db, actor.id, project_id, ctx)


@router.post(
    "/api/projects/{project_id}/access-requests",
    response_model=AccessRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def create_access_request(
    project_id: str,
    payload: AccessRequestCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.create_access_request(db, actor.id, project_id, payload, ctx)


@router.get("/api/access-requests", response_model=list[AccessRequestOut])
def list_access_queue(
    status_filter: AccessRequestStatus | None = Query(default=None, alias="status"),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_access_queue(db, actor.id, ctx, status_filter=status_filter)


@router.post("/api/access-requests/{request_id}/review", response_model=AccessRequestOut)
def review_access_request(
    request_id: str,
    payload: AccessRequestReviewRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.review_access_request(db, actor.id, request_id, payload, ctx)


@router.post("/api/projects/{project_id}/close", response_model=ProjectOut)
def close_project(
    project_id: str,
    payload: ProjectCloseRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.close_project(db, actor.id, project_id, payload, ctx)


# ---------- Tool accounts (IT views and corrects) ----------


@router.get("/api/external-identities", response_model=list[ExternalIdentityOut])
def list_external_identities(
    user_id: str = Query(..., min_length=1, max_length=36),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.list_external_identities(db, actor.id, user_id, ctx)


@router.patch("/api/external-identities/{identity_id}", response_model=ExternalIdentityOut)
def update_external_identity(
    identity_id: str,
    payload: ExternalIdentityUpdateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return project_service.update_external_identity(db, actor.id, identity_id, payload, ctx)
