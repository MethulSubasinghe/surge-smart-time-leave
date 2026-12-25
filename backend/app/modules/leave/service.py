from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.leave.calculation import policy_hours_for_year, scale_to_week
from app.modules.leave.models import (
    LeaveAdjustment,
    LeaveHoliday,
    LeavePolicy,
    LeaveRequestStatus,
    LeaveType,
)
from app.modules.leave.repository import leave_repo
from app.modules.leave.schemas import (
    AdjustmentCreateRequest,
    AdjustmentOut,
    BalanceOut,
    BalancesOut,
    HolidayCreateRequest,
    HolidayOut,
    LeavePolicyCreateRequest,
    LeavePolicyOut,
    LeaveTypeCreateRequest,
    LeaveTypeOut,
    LeaveTypeUpdateRequest,
)

APPROVED = (LeaveRequestStatus.APPROVED.value, LeaveRequestStatus.CANCELLATION_REQUESTED.value)
PENDING = (LeaveRequestStatus.PENDING.value, LeaveRequestStatus.AWAITING_SIGNOFF.value)


@dataclass(frozen=True)
class LeaveBalance:
    type_id: str
    type_code: str
    type_name: str
    is_active: bool
    entitlement_hours: Decimal
    adjustment_hours: Decimal
    used_hours: Decimal
    pending_hours: Decimal

    @property
    def available_hours(self) -> Decimal:
        return self.entitlement_hours + self.adjustment_hours - self.used_hours - self.pending_hours


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _type_out(t: LeaveType) -> LeaveTypeOut:
    return LeaveTypeOut(
        id=t.id,
        code=t.code,
        name=t.name,
        is_paid=t.is_paid,
        balance_limited=t.balance_limited,
        request_limit_hours=t.request_limit_hours,
        is_active=t.is_active,
    )


def _holiday_out(h: LeaveHoliday) -> HolidayOut:
    return HolidayOut(id=h.id, day=h.day, name=h.name)


class LeaveService:
    """Leave types, policies, holidays, adjustments and balances (US03, US04)."""

    def _get_actor_summary(self, db: Session, user_id: str) -> UserSummaryDTO:
        summary = identity_contract.get_user_summary(db, user_id)
        if summary is None or not summary.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Account is inactive or no longer exists.",
            )
        return summary

    def _audit(
        self,
        db: Session,
        actor: UserSummaryDTO,
        ctx: RequestContext,
        event_type: str,
        detail: str,
        *,
        outcome: str = "success",
        target_user_id: str | None = None,
        metadata: dict | None = None,
    ) -> None:
        identity_contract.record_audit_log(
            db,
            event_type=event_type,
            status=outcome,
            detail=detail,
            actor_user_id=actor.id,
            actor_email=actor.email,
            target_user_id=target_user_id,
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            metadata_json=metadata,
        )

    def _deny(
        self,
        db: Session,
        actor: UserSummaryDTO,
        ctx: RequestContext,
        detail: str,
        *,
        target_user_id: str | None = None,
    ) -> None:
        self._audit(db, actor, ctx, "rbac.denied", detail, outcome="denied", target_user_id=target_user_id)
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def _get_hr_actor(self, db: Session, user_id: str, ctx: RequestContext) -> UserSummaryDTO:
        actor = self._get_actor_summary(db, user_id)
        if not actor.is_hr:
            self._deny(db, actor, ctx, "Only HR can manage leave settings.")
        return actor

    def _get_type(self, db: Session, type_id: str) -> LeaveType:
        leave_type = leave_repo.get_type(db, type_id)
        if leave_type is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leave type not found.")
        return leave_type

    def _add_unique(self, db: Session, row, conflict_detail: str) -> None:
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise _conflict(conflict_detail)

    def _name(self, db: Session, user_id: str) -> str:
        summary = identity_contract.get_user_summary(db, user_id)
        return summary.full_name if summary else "Unknown"

    # ---------- Types ----------

    def list_types(self, db: Session, actor_user_id: str) -> list[LeaveTypeOut]:
        self._get_actor_summary(db, actor_user_id)
        return [_type_out(t) for t in leave_repo.list_types(db)]

    def create_type(
        self, db: Session, actor_user_id: str, payload: LeaveTypeCreateRequest, ctx: RequestContext
    ) -> LeaveTypeOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        leave_type = LeaveType(**payload.model_dump())
        self._add_unique(db, leave_type, f"A leave type with code '{payload.code}' already exists.")
        self._audit(
            db, actor, ctx, "leave.type_created", f"Leave type '{leave_type.name}' added.",
            metadata=payload.model_dump(mode="json"),
        )
        db.commit()
        return _type_out(leave_type)

    def update_type(
        self, db: Session, actor_user_id: str, type_id: str, payload: LeaveTypeUpdateRequest, ctx: RequestContext
    ) -> LeaveTypeOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        leave_type = self._get_type(db, type_id)
        changes = payload.model_dump(exclude_none=True)
        if not changes:
            raise _unprocessable("Nothing to change.")
        if payload.request_limit_hours is not None and leave_type.request_limit_hours is None:
            raise _unprocessable("This leave type has no limit per request.")
        before = _type_out(leave_type).model_dump(include=set(changes))
        for field, value in changes.items():
            setattr(leave_type, field, value)
        self._audit(
            db, actor, ctx, "leave.type_updated", f"Leave type '{leave_type.name}' changed.",
            metadata={
                "code": leave_type.code,
                "old": before,
                "new": _type_out(leave_type).model_dump(include=set(changes)),
            },
        )
        db.commit()
        return _type_out(leave_type)

    # ---------- Policies ----------

    def _policy_out(self, db: Session, p: LeavePolicy) -> LeavePolicyOut:
        return LeavePolicyOut(
            id=p.id,
            type_id=p.type_id,
            hours_per_year=p.hours_per_year,
            effective_from=p.effective_from,
            created_by_name=self._name(db, p.created_by_user_id) if p.created_by_user_id else None,
            created_at=p.created_at,
        )

    def list_policies(self, db: Session, actor_user_id: str, ctx: RequestContext) -> list[LeavePolicyOut]:
        self._get_hr_actor(db, actor_user_id, ctx)
        return [self._policy_out(db, p) for p in leave_repo.list_policies(db)]

    def add_policy(
        self, db: Session, actor_user_id: str, payload: LeavePolicyCreateRequest, ctx: RequestContext, *, today: date
    ) -> LeavePolicyOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        leave_type = self._get_type(db, payload.type_id)
        if not leave_type.balance_limited:
            raise _unprocessable("Only a type with a yearly balance has policies.")
        # The same start date again corrects that policy, this year's included; the audit log keeps the old hours.
        policy = next(
            (p for p in leave_repo.list_policies(db, type_id=leave_type.id)
             if p.effective_from == payload.effective_from and p.effective_from.year >= today.year),
            None,
        )
        old_hours = None
        if policy is not None:
            old_hours = float(policy.hours_per_year)
            policy.hours_per_year, policy.created_by_user_id = payload.hours_per_year, actor.id
        elif payload.effective_from < today:
            raise _unprocessable("A policy cannot start in the past.")
        else:
            policy = LeavePolicy(**payload.model_dump(), created_by_user_id=actor.id)
            self._add_unique(db, policy, "This leave type already has a policy starting on that date.")
        self._audit(
            db, actor, ctx, "leave.policy_added" if old_hours is None else "leave.policy_corrected",
            f"{leave_type.name}: {policy.hours_per_year}h a year from {policy.effective_from}.",
            metadata={
                "type_code": leave_type.code, "old_hours": old_hours,
                **payload.model_dump(mode="json", exclude={"type_id"}),
            },
        )
        db.commit()
        return self._policy_out(db, policy)

    # ---------- Holidays ----------

    def list_holidays(self, db: Session, actor_user_id: str, *, year: int) -> list[HolidayOut]:
        self._get_actor_summary(db, actor_user_id)
        rows = leave_repo.list_holidays(db, start=date(year, 1, 1), end=date(year, 12, 31))
        return [_holiday_out(h) for h in rows]

    def add_holiday(
        self, db: Session, actor_user_id: str, payload: HolidayCreateRequest, ctx: RequestContext, *, today: date
    ) -> HolidayOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        if payload.day < today:
            raise _unprocessable("A holiday in the past cannot be added.")
        holiday = LeaveHoliday(day=payload.day, name=payload.name)
        self._add_unique(db, holiday, "There is already a holiday on that date.")
        self._audit(db, actor, ctx, "leave.holiday_added", f"Holiday added: {holiday.name}, {holiday.day}.")
        db.commit()
        return _holiday_out(holiday)

    def delete_holiday(
        self, db: Session, actor_user_id: str, holiday_id: str, ctx: RequestContext, *, today: date
    ) -> HolidayOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        holiday = leave_repo.get_holiday(db, holiday_id)
        if holiday is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Holiday not found.")
        if holiday.day < today:
            raise _unprocessable("A holiday in the past cannot be deleted.")
        out = _holiday_out(holiday)
        db.delete(holiday)
        self._audit(db, actor, ctx, "leave.holiday_deleted", f"Holiday deleted: {out.name}, {out.day}.")
        db.commit()
        return out

    # ---------- Adjustments ----------

    def _adjustment_out(self, db: Session, a: LeaveAdjustment) -> AdjustmentOut:
        return AdjustmentOut(
            id=a.id,
            user_id=a.user_id,
            user_name=self._name(db, a.user_id),
            type_id=a.type_id,
            year=a.year,
            hours=a.hours,
            reason=a.reason,
            created_by_name=self._name(db, a.created_by_user_id),
            created_at=a.created_at,
        )

    def list_adjustments(
        self, db: Session, actor_user_id: str, ctx: RequestContext, *, user_id: str | None, year: int | None
    ) -> list[AdjustmentOut]:
        self._get_hr_actor(db, actor_user_id, ctx)
        return [self._adjustment_out(db, a) for a in leave_repo.list_adjustments(db, user_id=user_id, year=year)]

    def add_adjustment(
        self, db: Session, actor_user_id: str, payload: AdjustmentCreateRequest, ctx: RequestContext
    ) -> AdjustmentOut:
        actor = self._get_hr_actor(db, actor_user_id, ctx)
        if identity_contract.get_user_summary(db, payload.user_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
        if payload.user_id == actor.id:
            self._deny(db, actor, ctx, "Another HR team member must adjust your balance.")
        leave_type = self._get_type(db, payload.type_id)
        if not leave_type.balance_limited:
            raise _unprocessable("Only a type with a yearly balance can be adjusted.")
        leave_repo.lock_account(db, payload.user_id)
        adjustment = LeaveAdjustment(**payload.model_dump(), created_by_user_id=actor.id)
        db.add(adjustment)
        # The reason may be personal, so it stays on the adjustment and out of the audit log.
        self._audit(
            db, actor, ctx, "leave.balance_adjusted",
            f"{leave_type.name} {payload.year} adjusted by {payload.hours:+}h.",
            target_user_id=payload.user_id,
            metadata={"type_code": leave_type.code, "year": payload.year, "hours": float(payload.hours)},
        )
        db.commit()
        return self._adjustment_out(db, adjustment)

    # ---------- Balances ----------

    def calculate_balances(self, db: Session, person: UserSummaryDTO, year: int) -> list[LeaveBalance]:
        """One entry per type with a yearly balance. Calculated every time, never stored (D2)."""
        hours = leave_repo.paid_hours_by_type_and_status(db, user_id=person.id, year=year)
        adjustments = leave_repo.list_adjustments(db, user_id=person.id, year=year)
        policies = leave_repo.list_policies(db)
        result = []
        for t in leave_repo.list_types(db):
            if not t.balance_limited:
                continue
            yearly = policy_hours_for_year(
                [(p.effective_from, p.hours_per_year) for p in policies if p.type_id == t.id], year
            )
            result.append(LeaveBalance(
                type_id=t.id,
                type_code=t.code,
                type_name=t.name,
                is_active=t.is_active,
                entitlement_hours=(
                    scale_to_week(yearly, person.weekly_capacity_hours) if person.paid_leave_eligible else Decimal(0)
                ),
                adjustment_hours=sum((a.hours for a in adjustments if a.type_id == t.id), Decimal(0)),
                used_hours=sum((hours.get((t.id, s), Decimal(0)) for s in APPROVED), Decimal(0)),
                pending_hours=sum((hours.get((t.id, s), Decimal(0)) for s in PENDING), Decimal(0)),
            ))
        return result

    def get_balances(
        self, db: Session, actor_user_id: str, user_id: str, ctx: RequestContext, *, year: int
    ) -> BalancesOut:
        actor = self._get_actor_summary(db, actor_user_id)
        person = identity_contract.get_user_summary(db, user_id)
        if not (actor.is_hr or actor.id == user_id or (person and person.manager_id == actor.id)):
            self._deny(
                db, actor, ctx, "You can only view your own leave balances or those of your direct reports.",
                target_user_id=person.id if person else None,
            )
        if person is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Employee not found.")
        return BalancesOut(
            user_id=person.id,
            user_name=person.full_name,
            year=year,
            paid_leave_eligible=person.paid_leave_eligible,
            balances=[
                BalanceOut(
                    type_id=b.type_id,
                    type_code=b.type_code,
                    type_name=b.type_name,
                    is_active=b.is_active,
                    entitlement_hours=b.entitlement_hours,
                    adjustment_hours=b.adjustment_hours,
                    used_hours=b.used_hours,
                    pending_hours=b.pending_hours,
                    available_hours=b.available_hours,
                )
                for b in self.calculate_balances(db, person, year)
            ],
        )


leave_service = LeaveService()
