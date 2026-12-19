from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.timesheets.schemas import (
    ApprovalDecisionRequest,
    ApprovalSliceDetailOut,
    TimesheetEntryCreate,
    TimesheetEntryUpdate,
    TimesheetOut,
    TimesheetPolicyOut,
    TimesheetPolicyUpdate,
)
from app.modules.timesheets.service import timesheet_service

router = APIRouter(tags=["Pre-filled Timesheets & Split Approvals"])


@router.get("/api/timesheets/my", response_model=TimesheetOut)
def get_my_timesheet(
    week_start: date | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.load_or_create_draft(db, actor.id, week_start=week_start)


@router.get("/api/timesheets/policy", response_model=TimesheetPolicyOut)
def get_timesheet_policy(
    _actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.get_policy(db)


@router.put("/api/timesheets/policy", response_model=TimesheetPolicyOut)
def update_timesheet_policy(
    payload: TimesheetPolicyUpdate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.update_policy(db, actor.id, payload, ctx)


@router.get("/api/timesheets/approvals", response_model=list[ApprovalSliceDetailOut])
def list_timesheet_approvals(
    status_filter: str | None = Query(default=None, alias="status"),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.list_approval_queue(db, actor.id, ctx, status_filter=status_filter)


@router.post("/api/timesheets/approvals/{slice_id}/decision", response_model=ApprovalSliceDetailOut)
def decide_timesheet_approval(
    slice_id: str,
    payload: ApprovalDecisionRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.decide_approval_slice(db, actor.id, slice_id, payload, ctx)


@router.post("/api/timesheets/{timesheet_id}/refresh-suggestions", response_model=TimesheetOut)
def refresh_timesheet_suggestions(
    timesheet_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.refresh_suggestions(db, actor.id, timesheet_id)


@router.post("/api/timesheets/{timesheet_id}/entries", response_model=TimesheetOut)
def add_timesheet_entry(
    timesheet_id: str,
    payload: TimesheetEntryCreate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.add_entry(db, actor.id, timesheet_id, payload)


@router.patch("/api/timesheets/{timesheet_id}/entries/{entry_id}", response_model=TimesheetOut)
def update_timesheet_entry(
    timesheet_id: str,
    entry_id: str,
    payload: TimesheetEntryUpdate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.update_entry(db, actor.id, timesheet_id, entry_id, payload)


@router.delete("/api/timesheets/{timesheet_id}/entries/{entry_id}", response_model=TimesheetOut)
def delete_timesheet_entry(
    timesheet_id: str,
    entry_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.delete_entry(db, actor.id, timesheet_id, entry_id)


@router.post("/api/timesheets/{timesheet_id}/submit", response_model=TimesheetOut)
def submit_timesheet(
    timesheet_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.submit_timesheet(db, actor.id, timesheet_id, ctx)
