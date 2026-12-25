from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dates import business_today
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.leave.schemas import (
    AdjustmentCreateRequest,
    AdjustmentOut,
    BalancesOut,
    HolidayCreateRequest,
    HolidayOut,
    LeavePolicyCreateRequest,
    LeavePolicyOut,
    LeaveTypeCreateRequest,
    LeaveTypeOut,
    LeaveTypeUpdateRequest,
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
    """HR may view anyone; a manager their direct reports; everyone else only themselves."""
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
