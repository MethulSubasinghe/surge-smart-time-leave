from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dates import business_today
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.timesheets.schemas import (
    ApprovalDecisionOut,
    ApprovalOut,
    LeaveCorrectionNeededOut,
    LeaveCorrectionOut,
    LeaveCorrectionRequest,
    LineUpdateRequest,
    ManualLineRequest,
    ReturnRequest,
    SubmitRequest,
    TimesheetOut,
    VarianceSettings,
)
from app.modules.timesheets.service import timesheet_service

router = APIRouter(tags=["Timesheets"])


@router.get("/api/timesheets/me", response_model=TimesheetOut)
def get_my_timesheet(
    week_start: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.get_my_week(db, actor.id, week_start)


@router.patch("/api/timesheets/lines/{line_id}", response_model=TimesheetOut)
def update_line(
    line_id: str,
    payload: LineUpdateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.update_line(db, actor.id, line_id, payload, ctx)


@router.post("/api/timesheets/{timesheet_id}/lines", response_model=TimesheetOut, status_code=status.HTTP_201_CREATED)
def add_manual_line(
    timesheet_id: str,
    payload: ManualLineRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.add_manual_line(db, actor.id, timesheet_id, payload, ctx)


@router.post("/api/timesheets/{timesheet_id}/submit", response_model=TimesheetOut)
def submit_timesheet(
    timesheet_id: str,
    payload: SubmitRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.submit(db, actor.id, timesheet_id, payload, ctx)


@router.get("/api/timesheets/approvals", response_model=list[ApprovalOut])
def list_my_approvals(
    status_filter: Literal["pending", "approved"] = Query("pending", alias="status"),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return timesheet_service.list_approvals(db, actor.id, status_filter)


@router.post("/api/timesheets/approvals/{approval_id}/approve", response_model=ApprovalDecisionOut)
def approve_step(
    approval_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.approve(db, actor.id, approval_id, ctx)


@router.post("/api/timesheets/approvals/{approval_id}/return", response_model=ApprovalDecisionOut)
def return_timesheet(
    approval_id: str,
    payload: ReturnRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.return_sheet(db, actor.id, approval_id, payload, ctx)


@router.post("/api/timesheets/{timesheet_id}/reopen", response_model=ApprovalDecisionOut)
def reopen_timesheet(
    timesheet_id: str,
    payload: ReturnRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.reopen(db, actor.id, timesheet_id, payload, ctx)


@router.get("/api/timesheets/leave-corrections", response_model=list[LeaveCorrectionNeededOut])
def list_leave_corrections(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """HR only: other people's approved leave that a submitted or approved timesheet does not show."""
    return timesheet_service.list_leave_corrections(db, actor.id, ctx)


@router.post("/api/timesheets/leave-corrections", response_model=LeaveCorrectionOut)
def correct_leave(
    payload: LeaveCorrectionRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """HR only, never their own leave. Every timesheet that no longer matches goes back to the employee."""
    return timesheet_service.correct_leave(db, actor.id, payload, ctx, today=business_today())


@router.get("/api/settings/variance", response_model=VarianceSettings)
def get_variance_settings(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.get_variance_settings(db, actor.id, ctx)


@router.put("/api/settings/variance", response_model=VarianceSettings)
def update_variance_settings(
    payload: VarianceSettings,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return timesheet_service.update_variance_settings(db, actor.id, payload, ctx)
