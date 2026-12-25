from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dates import business_today
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.leave.models import LeaveRequestStatus
from app.modules.leave.schemas import (
    AdjustmentCreateRequest,
    AdjustmentOut,
    ApproveRequest,
    BalancesOut,
    CancellationDecisionRequest,
    CancelRequest,
    HolidayCreateRequest,
    HolidayOut,
    HrLeaveRequestOut,
    InterpretOut,
    InterpretRequest,
    LeaveApprovalOut,
    LeaveCreateRequest,
    LeaveDecisionOut,
    LeavePolicyCreateRequest,
    LeavePolicyOut,
    LeavePreviewOut,
    LeavePreviewRequest,
    LeaveRequestOut,
    LeaveTypeCreateRequest,
    LeaveTypeOut,
    LeaveTypeUpdateRequest,
    RejectRequest,
    SignOffRequest,
)
from app.modules.leave.service import leave_service

router = APIRouter(tags=["Leave"])

Year = Query(default=None, ge=2000, le=2100, description="Defaults to the current year.")


# Declared before /{user_id} so "me" is not read as an id.
@router.get("/api/leave/balances/me", response_model=BalancesOut)
def get_my_balances(
    year: int | None = Year,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.get_balances(db, actor.id, actor.id, ctx, year=year or business_today().year)


@router.get("/api/leave/balances/{user_id}", response_model=BalancesOut)
def get_balances(
    user_id: str,
    year: int | None = Year,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """HR may view anyone; an approver the people whose leave they approve; everyone else only themselves."""
    return leave_service.get_balances(db, actor.id, user_id, ctx, year=year or business_today().year)


@router.get("/api/leave/types", response_model=list[LeaveTypeOut])
def list_types(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return leave_service.list_types(db, actor.id)


@router.post("/api/leave/types", response_model=LeaveTypeOut, status_code=status.HTTP_201_CREATED)
def create_type(
    payload: LeaveTypeCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.create_type(db, actor.id, payload, ctx)


@router.patch("/api/leave/types/{type_id}", response_model=LeaveTypeOut)
def update_type(
    type_id: str,
    payload: LeaveTypeUpdateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.update_type(db, actor.id, type_id, payload, ctx)


@router.get("/api/leave/policies", response_model=list[LeavePolicyOut])
def list_policies(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.list_policies(db, actor.id, ctx)


@router.post("/api/leave/policies", response_model=LeavePolicyOut, status_code=status.HTTP_201_CREATED)
def add_policy(
    payload: LeavePolicyCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """
    Adds a policy; policies are never edited or deleted. A year's entitlement comes from the policy in
    force on 1 January, so a change in the middle of a year takes effect the next year. Only when no
    policy was in force on 1 January does the first one that starts during the year apply.
    """
    return leave_service.add_policy(db, actor.id, payload, ctx, today=business_today())


@router.get("/api/leave/holidays", response_model=list[HolidayOut])
def list_holidays(
    year: int | None = Year,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return leave_service.list_holidays(db, actor.id, year=year or business_today().year)


@router.post("/api/leave/holidays", response_model=HolidayOut, status_code=status.HTTP_201_CREATED)
def add_holiday(
    payload: HolidayCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.add_holiday(db, actor.id, payload, ctx, today=business_today())


@router.delete("/api/leave/holidays/{holiday_id}", response_model=HolidayOut)
def delete_holiday(
    holiday_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.delete_holiday(db, actor.id, holiday_id, ctx, today=business_today())


@router.get("/api/leave/adjustments", response_model=list[AdjustmentOut])
def list_adjustments(
    user_id: str | None = Query(default=None),
    year: int | None = Query(default=None, ge=2000, le=2100),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.list_adjustments(db, actor.id, ctx, user_id=user_id, year=year)


@router.post("/api/leave/adjustments", response_model=AdjustmentOut, status_code=status.HTTP_201_CREATED)
def add_adjustment(
    payload: AdjustmentCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.add_adjustment(db, actor.id, payload, ctx)


# ---------- Requests (US05, US06, US11) ----------


@router.post("/api/leave/preview", response_model=LeavePreviewOut)
def preview_leave(
    payload: LeavePreviewRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The figures and warnings of a request, or the reason it would be refused. Saves nothing."""
    return leave_service.preview(db, actor.id, payload, today=business_today())


@router.post("/api/leave/interpret", response_model=InterpretOut)
def interpret_leave(
    payload: InterpretRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Reads one sentence into form values, or asks one question. The text is neither saved nor logged."""
    return leave_service.interpret(db, actor.id, payload.text, today=business_today())


@router.post("/api/leave/requests", response_model=LeaveRequestOut, status_code=status.HTTP_201_CREATED)
def create_leave_request(
    payload: LeaveCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """Sending the same client_request_id again returns the first request."""
    return leave_service.create_request(db, actor.id, payload, ctx, today=business_today())


@router.get("/api/leave/requests/me", response_model=list[LeaveRequestOut])
def list_my_leave_requests(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return leave_service.list_my_requests(db, actor.id)


@router.get("/api/leave/requests", response_model=list[HrLeaveRequestOut])
def list_leave_requests(
    request_status: LeaveRequestStatus | None = Query(default=None, alias="status"),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """HR only."""
    return leave_service.list_requests_for_hr(db, actor.id, ctx, request_status=request_status)


@router.get("/api/leave/approvals", response_model=list[LeaveApprovalOut])
def list_leave_approvals(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """What the signed-in person can decide or sign off now."""
    return leave_service.list_waiting_for_me(db, actor.id, today=business_today())


@router.post("/api/leave/requests/{request_id}/withdraw", response_model=LeaveRequestOut)
def withdraw_leave_request(
    request_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.withdraw(db, actor.id, request_id, ctx)


@router.post("/api/leave/requests/{request_id}/approve", response_model=LeaveDecisionOut)
def approve_leave_request(
    request_id: str,
    payload: ApproveRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """409 with the new figures when more hours would be unpaid than the approver saw."""
    return leave_service.approve(db, actor.id, request_id, payload, ctx, today=business_today())


@router.post("/api/leave/requests/{request_id}/reject", response_model=LeaveDecisionOut)
def reject_leave_request(
    request_id: str,
    payload: RejectRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.reject(db, actor.id, request_id, payload, ctx)


@router.post("/api/leave/requests/{request_id}/signoff", response_model=LeaveDecisionOut)
def sign_off_leave_request(
    request_id: str,
    payload: SignOffRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return leave_service.sign_off(db, actor.id, request_id, payload, ctx, today=business_today())


@router.post("/api/leave/requests/{request_id}/cancel", response_model=LeaveRequestOut)
def cancel_leave_request(
    request_id: str,
    payload: CancelRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """Asks the approver to cancel approved leave; it stays valid until they agree. 409 when HR has to correct it."""
    return leave_service.request_cancellation(db, actor.id, request_id, payload, ctx, today=business_today())


@router.post("/api/leave/requests/{request_id}/cancellation", response_model=LeaveDecisionOut)
def decide_leave_cancellation(
    request_id: str,
    payload: CancellationDecisionRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    """The current approver agrees, or refuses with a reason and the leave stays approved."""
    return leave_service.decide_cancellation(db, actor.id, request_id, payload, ctx, today=business_today())
