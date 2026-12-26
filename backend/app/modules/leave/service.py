from collections import defaultdict
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import groupby

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.events import DomainEvent, event_bus
from app.core.working_time import WORK_END, WORK_START, day_limit
from app.modules.identity.contracts import UserSummaryDTO, identity_contract
from app.modules.identity.service import RequestContext
from app.modules.leave.calculation import (
    LeaveDay,
    calculate_leave,
    pay_earliest,
    policy_hours_for_year,
    scale_to_week,
    week_start,
)
from app.modules.leave.models import (
    LeaveAdjustment,
    LeaveCancellation,
    LeaveHoliday,
    LeavePaidException,
    LeavePart,
    LeavePolicy,
    LeaveRequest,
    LeaveRequestDay,
    LeaveRequestStatus,
    LeaveType,
)
from app.modules.leave.phrases import read_phrase
from app.modules.leave.repository import leave_repo
from app.modules.leave.schemas import (
    AdjustmentCreateRequest,
    AdjustmentOut,
    ApproveRequest,
    BalanceChangeOut,
    BalanceOut,
    BalancesOut,
    CancellationDecisionRequest,
    CancellationOut,
    CancelRequest,
    HolidayCreateRequest,
    HolidayOut,
    HrLeaveRequestOut,
    InterpretOut,
    LeaveApprovalOut,
    LeaveCreateRequest,
    LeaveDayOut,
    LeaveDecisionOut,
    LeaveFigures,
    LeavePolicyCreateRequest,
    LeavePolicyOut,
    LeavePreviewOut,
    LeavePreviewRequest,
    LeaveRequestOut,
    LeaveTypeCreateRequest,
    LeaveTypeOut,
    LeaveTypeUpdateRequest,
    LeaveWarningOut,
    LeaveWeekOut,
    PaidExceptionOut,
    RejectRequest,
    SignOffRequest,
)
from app.modules.projects.contracts import projects_contract

APPROVED = (LeaveRequestStatus.APPROVED.value, LeaveRequestStatus.CANCELLATION_REQUESTED.value)
PENDING = (LeaveRequestStatus.PENDING.value, LeaveRequestStatus.AWAITING_SIGNOFF.value)
FOR_APPROVER = (LeaveRequestStatus.PENDING.value, LeaveRequestStatus.CANCELLATION_REQUESTED.value)
WeekGuard = Callable[[Session, str, Collection[date]], bool]  # see LeaveContract.register_week_guard
# Proposed limits, to be confirmed by HR.
MAX_SICK_DAYS_BACK = 14  # other types cannot start in the past
MAX_REQUEST_DAYS = 60  # calendar days


@dataclass(frozen=True)
class LeavePeriod:
    """When one request is, for other modules: never its type or a reason."""

    request_id: str
    user_id: str
    start: date
    end: date
    days: frozenset[date]  # the days that count hours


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


def _holiday_dates(db: Session, start: date, end: date) -> set[date]:
    return {h.day for h in leave_repo.list_holidays(db, start=start, end=end)}


def _day_out(day: LeaveDay, paid: Decimal) -> LeaveDayOut:
    return LeaveDayOut(
        day=day.day, start_time=day.start, end_time=day.end,
        hours=day.hours, paid_hours=paid, unpaid_hours=day.hours - paid,
    )


def _saved_day(row: LeaveRequestDay) -> LeaveDay:
    return LeaveDay(row.day, row.paid_hours + row.unpaid_hours, row.start_time, row.end_time)


def _saved_days_out(rows: list[LeaveRequestDay], exception: LeavePaidException | None) -> list[LeaveDayOut]:
    """As decided: with an approved exception every hour is paid."""
    all_paid = exception is not None and exception.approved is True
    return [_day_out(d, d.hours if all_paid else row.paid_hours) for d, row in ((_saved_day(r), r) for r in rows)]


def _same_form(request: LeaveRequest, rows: list[LeaveRequestDay], payload: LeaveCreateRequest) -> bool:
    """The saved request has this type, dates, part and times (only times inside the working day are saved)."""
    first = rows[0]
    if (request.type_id, first.day, rows[-1].day, first.part) != (
        payload.type_id, payload.start_date, payload.end_date, payload.part.value
    ):
        return False
    return payload.part != LeavePart.CUSTOM or bool(payload.start_time and payload.end_time) and (
        (max(payload.start_time, WORK_START), min(payload.end_time, WORK_END)) == (first.start_time, first.end_time)
    )


def _require_status(request: LeaveRequest, *allowed: str) -> None:
    if request.status not in allowed:
        raise _conflict(f"This leave request is already {request.status.replace('_', ' ')}.")


def _may_use(person: UserSummaryDTO, leave_type: LeaveType) -> bool:
    return person.paid_leave_eligible or not leave_type.is_paid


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


def _request_state(request: LeaveRequest, rows: list[LeaveRequestDay]) -> dict:
    """What the audit log keeps of a request."""
    return {
        "status": request.status,
        "hours": float(sum(r.paid_hours + r.unpaid_hours for r in rows)),
        "unpaid_hours": float(sum(r.unpaid_hours for r in rows)),
    }


class LeaveService:
    """Leave types, policies, holidays, adjustments and balances (US03, US04); requests (US05, US06, US11, US12, US14)."""

    week_guard: WeekGuard | None = None  # set by timesheets through the contract (D5)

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
        actor: UserSummaryDTO | None,  # None = the system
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
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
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
        old_total = float(sum(
            a.hours for a in leave_repo.list_adjustments(db, user_id=payload.user_id, year=payload.year)
            if a.type_id == leave_type.id))
        adjustment = LeaveAdjustment(**payload.model_dump(), created_by_user_id=actor.id)
        db.add(adjustment)
        db.flush()
        # The reason and the type (sick leave) are personal: they stay on the adjustment, which only HR can open.
        self._audit(
            db, actor, ctx, "leave.balance_adjusted",
            f"Leave balance {payload.year} adjusted by {payload.hours:+}h.",
            target_user_id=payload.user_id,
            metadata={"adjustment_id": adjustment.id, "year": payload.year, "hours": float(payload.hours),
                      "old_adjustment_total": old_total, "new_adjustment_total": old_total + float(payload.hours)},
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
        if not (
            actor.is_hr or actor.id == user_id
            or (person and identity_contract.final_approver_id(db, person) == actor.id)
        ):
            self._deny(
                db, actor, ctx, "You can only view your own leave balances or those of people whose leave you approve.",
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

    # ---------- Figures of a request, always calculated on the server ----------

    def _others(
        self, db: Session, user_id: str, days: list[LeaveDay], *, exclude_request_id: str | None = None
    ) -> list[tuple[LeaveRequestDay, str]]:
        """The person's other active leave in every week this leave touches."""
        return leave_repo.list_leave_days(
            db, user_id=user_id, start=week_start(days[0].day), end=week_start(days[-1].day) + timedelta(days=6),
            statuses=PENDING + APPROVED, exclude_request_id=exclude_request_id,
        )

    def _refuse_overlap(self, days: list[LeaveDay], others: list[tuple[LeaveRequestDay, str]]) -> None:
        by_day = {d.day: d for d in days if d.hours}
        for row, _ in others:
            d = by_day.get(row.day)
            if d and d.start < row.end_time and row.start_time < d.end:
                raise _conflict(f"This overlaps other leave on {row.day}.")

    def _requested_days(
        self, db: Session, person: UserSummaryDTO, leave_type: LeaveType, payload: LeavePreviewRequest, *, today: date
    ) -> tuple[list[LeaveDay], list[tuple[LeaveRequestDay, str]]]:
        """Every rule that refuses a request (US05), and the person's other leave in those weeks."""
        if not leave_type.is_active:
            raise _unprocessable("This leave type can no longer be requested.")
        if not _may_use(person, leave_type):
            raise _unprocessable("You can only request unpaid leave.")
        start, end = payload.start_date, payload.end_date
        if leave_type.code == "sick":
            if start < today - timedelta(days=MAX_SICK_DAYS_BACK):
                raise _unprocessable(f"Sick leave can start at most {MAX_SICK_DAYS_BACK} days ago.")
        elif start < today:
            raise _unprocessable("This leave cannot start in the past.")
        if (end - start).days >= MAX_REQUEST_DAYS:
            raise _unprocessable(f"One request can cover at most {MAX_REQUEST_DAYS} calendar days.")
        try:
            days = calculate_leave(
                person.weekly_capacity_hours, start, end, _holiday_dates(db, start, end),
                payload.part, payload.start_time, payload.end_time,
            )
        except ValueError as e:
            raise _unprocessable(str(e))
        if not any(d.hours for d in days):
            raise _unprocessable("There is no working time in this period.")

        others = self._others(db, person.id, days)
        self._refuse_overlap(days, others)
        # Rounding each part of a day to 0.25h must not add up to more than the day.
        taken: dict[date, Decimal] = defaultdict(Decimal)
        for row, _ in others:
            taken[row.day] += row.paid_hours + row.unpaid_hours
        days = [
            replace(d, hours=min(d.hours, max(day_limit(person.weekly_capacity_hours, d.day) - taken[d.day], Decimal(0))))
            for d in days
        ]
        if not any(d.hours for d in days):
            raise _conflict("Your other leave already covers the working hours of that day.")
        return days, others

    def _split(
        self, db: Session, person: UserSummaryDTO, leave_type: LeaveType, days: list[LeaveDay],
        saved: LeaveRequest | None = None,
    ) -> tuple[list[Decimal], list[BalanceChangeOut]]:
        """
        Paid hours of each day, and the balance of each year before and after. A new request comes after
        everything waiting; a saved one only after the waiting requests submitted before it.
        """
        hours = [d.hours for d in days]
        if not (leave_type.is_paid and person.paid_leave_eligible):
            return [Decimal(0)] * len(days), []
        if leave_type.request_limit_hours is not None:
            return pay_earliest(hours, scale_to_week(leave_type.request_limit_hours, person.weekly_capacity_hours)), []
        if not leave_type.balance_limited:
            return hours, []
        paid: list[Decimal] = []
        balances = []
        for year, group in groupby(days, key=lambda d: d.day.year):
            balance = next(b for b in self.calculate_balances(db, person, year) if b.type_id == leave_type.id)
            before = balance.available_hours
            if saved is not None:
                older = leave_repo.paid_hours_submitted_before(db, saved, year=year, statuses=PENDING)
                before = max(before + balance.pending_hours - older, Decimal(0))
            paid_this_year = pay_earliest((d.hours for d in group), before)
            paid += paid_this_year
            balances.append(BalanceChangeOut(year=year, before_hours=before, after_hours=before - sum(paid_this_year)))
        return paid, balances

    def _weeks(
        self, db: Session, person: UserSummaryDTO, days: list[LeaveDay], others: list[tuple[LeaveRequestDay, str]]
    ) -> list[LeaveWeekOut]:
        """Hours left in each week with this leave taken, against the hours project managers planned (US33)."""
        off: dict[date, Decimal] = defaultdict(Decimal)
        for d in days:
            off[d.day] += d.hours
        for row, request_status in others:
            if request_status in APPROVED:
                off[row.day] += row.paid_hours + row.unpaid_hours
        result = []
        for start in sorted({week_start(d.day) for d in days if d.hours}):
            week = [start + timedelta(days=n) for n in range(7)]
            holidays = _holiday_dates(db, week[0], week[-1])
            available = sum(
                (max(day_limit(person.weekly_capacity_hours, d) - off[d], Decimal(0)) for d in week if d not in holidays),
                Decimal(0),
            )
            planned = [a.hours for a in projects_contract.list_allocations(db, week_start=start, user_id=person.id)]
            result.append(LeaveWeekOut(
                week_start=start, available_hours=available, planned_hours=sum(planned) if planned else None,
                short_hours=max(sum(planned, Decimal(0)) - available, Decimal(0)),
            ))
        return result

    def _figures(
        self, db: Session, person: UserSummaryDTO, leave_type: LeaveType, days: list[LeaveDay], part: str,
        others: list[tuple[LeaveRequestDay, str]], *, today: date, saved: LeaveRequest | None = None,
    ) -> LeaveFigures:
        paid, balances = self._split(db, person, leave_type, days, saved)
        total, paid_total = sum(d.hours for d in days), sum(paid)
        weeks = self._weeks(db, person, days, others)

        warnings = []
        if leave_type.is_paid and paid_total < total:
            limit = "the limit for one request" if leave_type.request_limit_hours is not None else "the balance"
            warnings.append(LeaveWarningOut(
                code="over_balance", message=f"{float(total - paid_total):g}h are above {limit} and will be unpaid."))
        teammates = projects_contract.list_teammate_ids(db, user_id=person.id, start=days[0].day, end=days[-1].day)
        absent = leave_repo.count_people_on_leave(
            db, user_ids=teammates, days=[d.day for d in days if d.hours], statuses=APPROVED)
        if absent:
            warnings.append(LeaveWarningOut(
                code="teammates_absent",
                message=f"{absent} {'teammate has' if absent == 1 else 'teammates have'} approved leave in this period."))
        for w in weeks:
            if w.short_hours:
                warnings.append(LeaveWarningOut(
                    code="below_allocation",
                    message=f"{w.available_hours:g}h are left in the week of {w.week_start}, "
                            f"{w.short_hours:g}h less than the {w.planned_hours:g}h planned on projects."))
        if leave_type.code == "sick" and days[0].day > today:
            warnings.append(LeaveWarningOut(code="future_sick", message="This sick leave starts in the future."))

        return LeaveFigures(
            start_date=days[0].day, end_date=days[-1].day, part=part,
            days=[_day_out(d, p) for d, p in zip(days, paid)],
            total_hours=total, paid_hours=paid_total, unpaid_hours=total - paid_total,
            balances=balances, weeks=weeks, warnings=warnings,
        )

    # ---------- Requests: the employee (US05, US11) ----------

    def _approver(self, db: Session, person: UserSummaryDTO) -> UserSummaryDTO | None:
        approver_id = identity_contract.final_approver_id(db, person)
        approver = identity_contract.get_user_summary(db, approver_id) if approver_id else None
        return approver if approver and approver.is_active and approver.id != person.id else None

    def _waiting_row(self, db: Session, request: LeaveRequest) -> LeaveRequest | LeaveCancellation:
        """Its approver_id says who has the open decision. A cancellation never changes who approved the leave."""
        if request.status == LeaveRequestStatus.CANCELLATION_REQUESTED.value:
            return leave_repo.latest_cancellation(db, request_id=request.id)
        return request

    def _current_approver(self, db: Session, request: LeaveRequest) -> UserSummaryDTO | None:
        """
        Who may decide a pending request or a cancellation now, whatever is saved on it; None when nobody can.
        For a person without a manager, any active Leadership member who already has the request keeps it.
        """
        person = identity_contract.get_user_summary(db, request.user_id)
        saved = identity_contract.get_user_summary(db, self._waiting_row(db, request).approver_id)
        if not person.manager_id and saved.is_active and saved.is_leadership and saved.id != person.id:
            return saved
        return self._approver(db, person)

    def _approver_name(self, db: Session, request: LeaveRequest) -> str:
        current = self._current_approver(db, request) if request.status == LeaveRequestStatus.PENDING.value else None
        return current.full_name if current else self._name(db, request.approver_id)

    def _cancellation_out(self, db: Session, request: LeaveRequest) -> CancellationOut | None:
        c = leave_repo.latest_cancellation(db, request_id=request.id)
        if c is None:
            return None
        current = self._current_approver(db, request) if c.approved is None else None
        return CancellationOut(
            reason=c.reason, approved=c.approved, decision_reason=c.decision_reason, requested_at=c.created_at,
            approver_name=current.full_name if current else self._name(db, c.decided_by_user_id or c.approver_id))

    def _require_approver(self, db: Session, person: UserSummaryDTO) -> UserSummaryDTO:
        approver = self._approver(db, person)
        if approver is None:
            why = "there is no other active Leadership member" if person.is_leadership else "you have no manager on record"
            raise _conflict(f"No one can approve your leave: {why}. Contact HR.")
        return approver

    def _request_out(self, db: Session, request: LeaveRequest) -> LeaveRequestOut:
        rows = leave_repo.list_days(db, request_id=request.id)
        exception = leave_repo.get_exception(db, request_id=request.id)
        days = _saved_days_out(rows, exception)
        leave_type = leave_repo.get_type(db, request.type_id)
        return LeaveRequestOut(
            id=request.id, type_id=leave_type.id, type_name=leave_type.name, status=request.status,
            start_date=rows[0].day, end_date=rows[-1].day, part=rows[0].part, days=days,
            total_hours=sum(d.hours for d in days),
            paid_hours=sum(d.paid_hours for d in days),
            unpaid_hours=sum(d.unpaid_hours for d in days),
            reason=request.reason, approver_name=self._approver_name(db, request),
            decision_reason=request.decision_reason,
            paid_exception=PaidExceptionOut(
                hours=exception.hours, approved=exception.approved, signoff_reason=exception.signoff_reason,
            ) if exception else None,
            cancellation=self._cancellation_out(db, request),
            can_withdraw=request.status in PENDING, submitted_at=request.created_at,
        )

    def _publish(
        self, db: Session, name: str, request: LeaveRequest, person: UserSummaryDTO, rows: list[LeaveRequestDay], **extra
    ) -> None:
        """Only what a notification may show: never the type or a reason."""
        event_bus.publish(DomainEvent(name, db=db, payload={
            "request_id": request.id, "user_id": person.id, "user_name": person.full_name,
            "start_date": rows[0].day.isoformat(), "end_date": rows[-1].day.isoformat(), **extra,
        }))

    def _audit_request(
        self, db: Session, actor: UserSummaryDTO | None, ctx: RequestContext, event_type: str, what: str,
        request: LeaveRequest, rows: list[LeaveRequestDay], *, old: dict | None = None,
    ) -> None:
        """Dates and hours only: never the type or a reason."""
        start, end = rows[0].day.isoformat(), rows[-1].day.isoformat()
        self._audit(
            db, actor, ctx, event_type, f"{what}: {start} to {end}.", target_user_id=request.user_id,
            metadata={
                "request_id": request.id, "start_date": start, "end_date": end, **_request_state(request, rows),
                **({"old": old} if old else {}),
            },
        )

    def preview(
        self, db: Session, actor_user_id: str, payload: LeavePreviewRequest, *, today: date
    ) -> LeavePreviewOut:
        """Same rules and figures as create_request; saves nothing."""
        person = self._get_actor_summary(db, actor_user_id)
        leave_type = self._get_type(db, payload.type_id)
        approver = self._require_approver(db, person)
        days, others = self._requested_days(db, person, leave_type, payload, today=today)
        figures = self._figures(db, person, leave_type, days, payload.part, others, today=today)
        return LeavePreviewOut(**figures.model_dump(), approver_name=approver.full_name)

    def create_request(
        self, db: Session, actor_user_id: str, payload: LeaveCreateRequest, ctx: RequestContext, *, today: date
    ) -> LeaveRequestOut:
        person = self._get_actor_summary(db, actor_user_id)
        leave_repo.lock_account(db, person.id)
        existing = leave_repo.get_request_by_client_id(
            db, user_id=person.id, client_request_id=payload.client_request_id)
        if existing is not None:  # the same form sent twice
            if not _same_form(existing, leave_repo.list_days(db, request_id=existing.id), payload):
                raise _conflict("This form was already sent with other details.")
            return self._request_out(db, existing)
        leave_type = self._get_type(db, payload.type_id)
        approver = self._require_approver(db, person)
        days, _ = self._requested_days(db, person, leave_type, payload, today=today)
        paid, _ = self._split(db, person, leave_type, days)

        request = LeaveRequest(
            user_id=person.id, type_id=leave_type.id, status=LeaveRequestStatus.PENDING.value, reason=payload.reason,
            approver_id=approver.id, client_request_id=payload.client_request_id,
        )
        db.add(request)
        db.flush()
        rows = [
            LeaveRequestDay(
                request_id=request.id, day=d.day, part=payload.part.value, start_time=d.start, end_time=d.end,
                paid_hours=p, unpaid_hours=d.hours - p,
            )
            for d, p in zip(days, paid)
        ]
        db.add_all(rows)
        self._audit_request(db, person, ctx, "leave.requested", "Leave requested", request, rows)
        db.commit()
        self._publish(db, "leave.requested", request, person, rows, recipient_ids=[approver.id], ref_id=request.id)
        return self._request_out(db, request)

    def list_my_requests(self, db: Session, actor_user_id: str) -> list[LeaveRequestOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        return [self._request_out(db, r) for r in leave_repo.list_requests(db, user_id=actor.id)]

    def _locked_request(self, db: Session, request_id: str) -> LeaveRequest:
        """Locks the person's account, then the request, and re-reads it: check the status only after this."""
        request = leave_repo.get_request(db, request_id)
        if request is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leave request not found.")
        leave_repo.lock_account(db, request.user_id)
        return leave_repo.get_request(db, request_id, for_update=True)

    def withdraw(self, db: Session, actor_user_id: str, request_id: str, ctx: RequestContext) -> LeaveRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._locked_request(db, request_id)
        if request.user_id != actor.id:
            self._deny(db, actor, ctx, "You can only withdraw your own leave request.", target_user_id=request.user_id)
        _require_status(request, *PENDING)
        request.status = LeaveRequestStatus.WITHDRAWN.value  # this alone releases the reserved hours (D2)
        rows = leave_repo.list_days(db, request_id=request.id)
        self._audit_request(db, actor, ctx, "leave.withdrawn", "Leave request withdrawn", request, rows)
        db.commit()
        return self._request_out(db, request)

    def interpret(self, db: Session, actor_user_id: str, text: str, *, today: date) -> InterpretOut:
        """Form values from one sentence (US14). The text must never reach the audit log, a log line or a table."""
        person = self._get_actor_summary(db, actor_user_id)
        read = read_phrase(text, today)
        leave_type = leave_repo.get_type_by_code(db, read.type) if read.type else None
        question = read.question
        if leave_type and not (leave_type.is_active and _may_use(person, leave_type)):
            leave_type, question = None, question or "You cannot use that type of leave. Which type would you like?"
        return InterpretOut(
            type_id=leave_type.id if leave_type else None, start_date=read.start, end_date=read.end, part=read.part,
            start_time=read.start_time, end_time=read.end_time, question=question,
        )

    # ---------- Cancelling approved leave (US12) ----------

    def _require_open_future(
        self, db: Session, request: LeaveRequest, rows: list[LeaveRequestDay], *, today: date
    ) -> None:
        """
        Only while holding the person's account lock until commit. A timesheet submission takes that lock before
        it reads the leave, so it has either committed, and the guard sees its week, or it will read the leave as
        decided here.
        """
        if self.week_guard is None:
            raise RuntimeError("No week guard is registered, so it is unknown which weeks are locked.")
        days = [r.day for r in rows if r.start_time]
        if min(days) <= today:
            raise _conflict("This leave has started or is over. HR must correct it.")
        if self.week_guard(db, request.user_id, days):
            raise _conflict("A timesheet that covers this leave is already submitted. HR must correct it.")

    def request_cancellation(
        self, db: Session, actor_user_id: str, request_id: str, payload: CancelRequest, ctx: RequestContext,
        *, today: date,
    ) -> LeaveRequestOut:
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._locked_request(db, request_id)
        if request.user_id != actor.id:
            self._deny(db, actor, ctx, "You can only cancel your own leave.", target_user_id=request.user_id)
        if request.status in PENDING:
            raise _conflict("This leave is not approved yet. Withdraw the request instead.")
        _require_status(request, LeaveRequestStatus.APPROVED.value)
        rows = leave_repo.list_days(db, request_id=request.id)
        self._require_open_future(db, request, rows, today=today)
        approver = self._current_approver(db, request) or self._require_approver(db, actor)
        request.status = LeaveRequestStatus.CANCELLATION_REQUESTED.value
        cancellation = LeaveCancellation(request_id=request.id, approver_id=approver.id, reason=payload.reason)
        db.add(cancellation)
        self._audit_request(
            db, actor, ctx, "leave.cancellation_requested", "Cancellation of approved leave requested", request, rows)
        db.commit()
        # The round's own id, so asking again after a refusal notifies again.
        self._publish(db, "leave.cancellation_requested", request, actor, rows,
                      recipient_ids=[approver.id], ref_id=cancellation.id)
        return self._request_out(db, request)

    def _close_cancellation(
        self, db: Session, actor: UserSummaryDTO, request: LeaveRequest, *, approved: bool, reason: str
    ) -> LeaveCancellation:
        cancellation = leave_repo.latest_cancellation(db, request_id=request.id)
        cancellation.approved, cancellation.decision_reason = approved, reason
        cancellation.decided_by_user_id, cancellation.decided_at = actor.id, datetime.now(timezone.utc)
        return cancellation

    def decide_cancellation(
        self, db: Session, actor_user_id: str, request_id: str, payload: CancellationDecisionRequest,
        ctx: RequestContext, *, today: date,
    ) -> LeaveDecisionOut:
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._request_to_decide(
            db, actor, request_id, ctx, LeaveRequestStatus.CANCELLATION_REQUESTED.value)
        rows = leave_repo.list_days(db, request_id=request.id)
        if payload.approve:
            self._require_open_future(db, request, rows, today=today)  # time has passed since it was asked
        # Cancelled is what gives the hours back (D2); refused leave was valid all along.
        request.status = (LeaveRequestStatus.CANCELLED if payload.approve else LeaveRequestStatus.APPROVED).value
        cancellation = self._close_cancellation(
            db, actor, request, approved=payload.approve, reason=payload.reason or "")
        event, what = (
            ("leave.cancelled", "Approved leave cancelled") if payload.approve
            else ("leave.cancellation_refused", "Cancellation of approved leave refused"))
        self._audit_request(db, actor, ctx, event, what, request, rows)
        person = identity_contract.get_user_summary(db, request.user_id)
        weeks_by_manager = self._freed_weeks_by_manager(db, person, rows) if payload.approve else {}
        db.commit()
        self._publish(db, event, request, person, rows, ref_id=cancellation.id)
        if weeks_by_manager:
            self._publish(db, "leave.hours_freed", request, person, rows, weeks_by_manager=weeks_by_manager)
        return LeaveDecisionOut(id=request.id, status=request.status)

    def _freed_weeks_by_manager(
        self, db: Session, person: UserSummaryDTO, rows: list[LeaveRequestDay]
    ) -> dict[str, list[dict]]:
        """For each project manager who planned hours in a week of this leave: the hours that are free again."""
        holidays, freed = _holiday_dates(db, rows[0].day, rows[-1].day), defaultdict(Decimal)
        for r in rows:
            if r.start_time and r.day not in holidays:
                freed[week_start(r.day)] += r.paid_hours + r.unpaid_hours
        result: dict[str, list[dict]] = defaultdict(list)
        for start, hours in freed.items():
            for manager_id in projects_contract.list_planning_manager_ids(db, week_start=start, user_id=person.id):
                result[manager_id].append({"week_start": start.isoformat(), "hours": float(hours)})
        return dict(result)

    def _cancellation_figures(self, db: Session, request: LeaveRequest, rows: list[LeaveRequestDay]) -> LeaveFigures:
        """The approved hours as they are, and the balances before and after they are given back."""
        days = _saved_days_out(rows, leave_repo.get_exception(db, request_id=request.id))
        person, balances = identity_contract.get_user_summary(db, request.user_id), []
        for year, group in groupby(rows, key=lambda r: r.day.year):
            given_back = sum(r.paid_hours for r in group)
            for b in self.calculate_balances(db, person, year):
                if b.type_id == request.type_id and given_back:
                    balances.append(BalanceChangeOut(
                        year=year, before_hours=b.available_hours, after_hours=b.available_hours + given_back))
        return LeaveFigures(
            start_date=rows[0].day, end_date=rows[-1].day, part=rows[0].part, days=days,
            total_hours=sum(d.hours for d in days), paid_hours=sum(d.paid_hours for d in days),
            unpaid_hours=sum(d.unpaid_hours for d in days), balances=balances, weeks=[], warnings=[],
        )

    # ---------- HR corrections, called by timesheets inside its transaction (US12) ----------

    def list_periods(self, db: Session, **filters) -> list[LeavePeriod]:
        rows: dict[str, list] = defaultdict(list)
        for row in leave_repo.list_periods(db, **filters):
            rows[row[0]].append(row)
        return [
            LeavePeriod(request_id, days[0][1], days[0][2], days[-1][2], frozenset(d for _, _, d, start in days if start))
            for request_id, days in rows.items()
        ]

    def lock_approved(self, db: Session, request_id: str) -> LeavePeriod:
        request = self._locked_request(db, request_id)
        if request.status not in APPROVED:
            raise _conflict(f"Only approved leave can be corrected. This request is {request.status.replace('_', ' ')}.")
        return self.list_periods(db, request_id=request_id)[0]

    def correct(
        self, db: Session, actor: UserSummaryDTO, request_id: str, ctx: RequestContext, *,
        remove_days: set[date] | None, reason: str,
    ) -> LeavePeriod:
        request, rows = leave_repo.get_request(db, request_id), leave_repo.list_days(db, request_id=request_id)
        old = _request_state(request, rows)
        if remove_days is None:
            what = "Leave cancelled by HR"
            if request.status == LeaveRequestStatus.CANCELLATION_REQUESTED.value:
                self._close_cancellation(db, actor, request, approved=True, reason=reason)
            request.status = LeaveRequestStatus.CANCELLED.value
        else:
            if remove_days - {r.day for r in rows}:
                raise _unprocessable("Choose only days of this leave.")
            with_hours = {r.day for r in rows if r.start_time}
            if empty := sorted(remove_days - with_hours):
                raise _conflict(f"There is no leave to remove on {', '.join(d.isoformat() for d in empty)}.")
            if remove_days == with_hours:
                raise _unprocessable("These are all the days of this leave. Cancel the whole leave instead.")
            what = f"Leave days removed by HR ({', '.join(d.isoformat() for d in sorted(remove_days))})"
            # Paid hours of the removed days first pay the unpaid days that stay, inside the year whose balance gave
            # them. Never more than this request had, so it keeps to its limit and takes nothing from other requests.
            by_year = leave_repo.get_type(db, request.type_id).balance_limited
            for _, group in groupby(rows, key=lambda r: r.day.year if by_year else None):
                group = list(group)
                freed = sum((r.paid_hours for r in group if r.day in remove_days), Decimal(0))
                for row in group:
                    if row.day in remove_days:  # like a weekend: the row stays, so the period stays readable
                        row.start_time = row.end_time = None
                        row.paid_hours = row.unpaid_hours = Decimal(0)
                for row, extra in zip(group, pay_earliest([r.unpaid_hours for r in group], freed)):
                    row.paid_hours, row.unpaid_hours = row.paid_hours + extra, row.unpaid_hours - extra
            if exception := leave_repo.get_exception(db, request_id=request_id):
                exception.hours = sum(r.unpaid_hours for r in rows)
        request.decision_reason = reason
        self._audit_request(db, actor, ctx, "leave.corrected", what, request, rows, old=old)
        db.flush()  # the caller reads the leave again before it commits
        left = frozenset(r.day for r in rows if r.start_time) if remove_days is not None else frozenset()
        return LeavePeriod(request.id, request.user_id, rows[0].day, rows[-1].day, left)

    # ---------- Requests: decisions (US06) ----------

    def _signers(self, db: Session, request: LeaveRequest) -> list[UserSummaryDTO]:
        """
        HR managers and Leadership as of now, but neither the employee nor the approver. While a request
        waits for sign-off its approver is the one who asked for it, even if the person's manager changes.
        """
        hr = [u for u in identity_contract.list_department_employees(db, "hr") if u.is_hr_manager]
        leaders = [u for u in identity_contract.list_department_employees(db, "leadership") if u.is_leadership]
        return [u for u in hr + leaders if u.id not in (request.user_id, request.approver_id)]

    def _current_figures(
        self, db: Session, request: LeaveRequest, rows: list[LeaveRequestDay], *, today: date,
        refuse_overlap: bool = False,
    ) -> LeaveFigures:
        """Of a waiting request, with the balance as it is now."""
        person = identity_contract.get_user_summary(db, request.user_id)
        days = [_saved_day(r) for r in rows]
        others = self._others(db, person.id, days, exclude_request_id=request.id)
        if refuse_overlap:
            self._refuse_overlap(days, others)
        return self._figures(
            db, person, leave_repo.get_type(db, request.type_id), days, rows[0].part, others, today=today,
            saved=request)

    def _recheck(
        self, db: Session, request: LeaveRequest, seen_unpaid_hours: Decimal, *, today: date
    ) -> tuple[list[LeaveRequestDay], LeaveFigures]:
        """Under the lock: the split as of now goes on the days, unless it is worse than the one on the screen."""
        rows = leave_repo.list_days(db, request_id=request.id)
        figures = self._current_figures(db, request, rows, today=today, refuse_overlap=True)
        if figures.unpaid_hours > seen_unpaid_hours:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "message": f"The balance has changed: {figures.unpaid_hours:g}h of this leave would now be unpaid. "
                           "Check the new figures and decide again.",
                **figures.model_dump(mode="json", include={"total_hours", "paid_hours", "unpaid_hours", "balances"}),
            })
        for row, day in zip(rows, figures.days):
            row.paid_hours, row.unpaid_hours = Decimal(str(day.paid_hours)), Decimal(str(day.unpaid_hours))
        return rows, figures

    def _finish_approval(
        self, db: Session, actor: UserSummaryDTO, request: LeaveRequest, rows: list[LeaveRequestDay],
        figures: LeaveFigures, ctx: RequestContext,
    ) -> LeaveDecisionOut:
        person = identity_contract.get_user_summary(db, request.user_id)
        request.status = LeaveRequestStatus.APPROVED.value
        self._audit_request(db, actor, ctx, "leave.approved", "Leave approved", request, rows)
        weeks_by_manager: dict[str, list[dict]] = defaultdict(list)
        for w in figures.weeks:
            if not w.short_hours:
                continue
            for manager_id in projects_contract.list_planning_manager_ids(
                    db, week_start=w.week_start, user_id=person.id):
                weeks_by_manager[manager_id].append(
                    {"week_start": w.week_start.isoformat(), "available": w.available_hours, "short": w.short_hours})
        db.commit()
        self._publish(db, "leave.approved", request, person, rows)
        if weeks_by_manager:
            self._publish(
                db, "leave.allocation_shortfall", request, person, rows, weeks_by_manager=dict(weeks_by_manager))
        return LeaveDecisionOut(id=request.id, status=request.status)

    def _request_to_decide(
        self, db: Session, actor: UserSummaryDTO, request_id: str, ctx: RequestContext,
        waiting_as: str = LeaveRequestStatus.PENDING.value,
    ) -> LeaveRequest:
        request = self._locked_request(db, request_id)
        row = self._waiting_row(db, request)
        if waiting_as == LeaveRequestStatus.CANCELLATION_REQUESTED.value:  # also when it is already decided
            row = leave_repo.latest_cancellation(db, request_id=request.id) or request
        approver_id = row.approver_id
        if request.status in FOR_APPROVER:
            approver = self._current_approver(db, request)
            approver_id = approver.id if approver else None
        if actor.id != approver_id or actor.id == request.user_id:
            self._deny(
                db, actor, ctx, "Only the assigned approver may decide this leave request.",
                target_user_id=request.user_id)
        _require_status(request, waiting_as)
        row.approver_id = actor.id  # it may not have moved to them yet
        return request

    def approve(
        self, db: Session, actor_user_id: str, request_id: str, payload: ApproveRequest, ctx: RequestContext,
        *, today: date,
    ) -> LeaveDecisionOut:
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._request_to_decide(db, actor, request_id, ctx)
        rows, figures = self._recheck(db, request, payload.unpaid_hours, today=today)
        if not payload.keep_paid:
            return self._finish_approval(db, actor, request, rows, figures, ctx)

        if not (figures.unpaid_hours and leave_repo.get_type(db, request.type_id).is_paid):
            raise _unprocessable("No hours of this leave are above the balance.")
        signers = self._signers(db, request)
        if not signers:
            raise _conflict("Nobody else can sign off paid leave above the balance, so these hours stay unpaid.")
        request.status = LeaveRequestStatus.AWAITING_SIGNOFF.value
        exception = LeavePaidException(
            request_id=request.id, hours=Decimal(str(figures.unpaid_hours)), reason=payload.paid_reason)
        db.add(exception)
        self._audit_request(
            db, actor, ctx, "leave.signoff_requested", "Sign-off requested to keep leave paid", request, rows)
        db.commit()
        self._publish(
            db, "leave.signoff_requested", request, identity_contract.get_user_summary(db, request.user_id), rows,
            recipient_ids=[u.id for u in signers], hours=figures.unpaid_hours, ref_id=exception.id)
        return LeaveDecisionOut(id=request.id, status=request.status)

    def reject(
        self, db: Session, actor_user_id: str, request_id: str, payload: RejectRequest, ctx: RequestContext
    ) -> LeaveDecisionOut:
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._request_to_decide(db, actor, request_id, ctx)
        request.status, request.decision_reason = LeaveRequestStatus.REJECTED.value, payload.reason
        rows = leave_repo.list_days(db, request_id=request.id)
        self._audit_request(db, actor, ctx, "leave.rejected", "Leave rejected", request, rows)
        db.commit()
        self._publish(
            db, "leave.rejected", request, identity_contract.get_user_summary(db, request.user_id), rows)
        return LeaveDecisionOut(id=request.id, status=request.status)

    def sign_off(
        self, db: Session, actor_user_id: str, request_id: str, payload: SignOffRequest, ctx: RequestContext,
        *, today: date,
    ) -> LeaveDecisionOut:
        """Yes keeps the hours above the balance paid; no leaves them unpaid. The leave is approved either way."""
        actor = self._get_actor_summary(db, actor_user_id)
        request = self._locked_request(db, request_id)
        if actor.id not in {u.id for u in self._signers(db, request)}:
            self._deny(
                db, actor, ctx,
                "Only an HR manager or Leadership member who is neither the employee nor the approver may sign this off.",
                target_user_id=request.user_id)
        _require_status(request, LeaveRequestStatus.AWAITING_SIGNOFF.value)
        rows, figures = self._recheck(db, request, payload.unpaid_hours, today=today)
        exception = leave_repo.get_exception(db, request_id=request.id)
        exception.hours = Decimal(str(figures.unpaid_hours))
        exception.approved, exception.signoff_reason = payload.approve, payload.reason
        exception.signed_off_by_user_id, exception.signed_off_at = actor.id, datetime.now(timezone.utc)
        event_type, what = (
            ("leave.paid_exception_approved", "Leave above the balance kept paid")
            if payload.approve else ("leave.paid_exception_refused", "Leave above the balance not kept paid"))
        self._audit_request(db, actor, ctx, event_type, what, request, rows)
        return self._finish_approval(db, actor, request, rows, figures, ctx)

    def list_waiting_for_me(self, db: Session, actor_user_id: str, *, today: date) -> list[LeaveApprovalOut]:
        """Requests this person can decide or sign off now, oldest first."""
        actor = self._get_actor_summary(db, actor_user_id)
        self.move_waiting_requests(db)  # again here, because an event can be lost (D8)
        waiting = [
            (r, stage)
            for s, stage in zip(FOR_APPROVER, ("approval", "cancellation"))
            for r in leave_repo.list_requests(db, status=s)
            if (approver := self._current_approver(db, r)) and approver.id == actor.id
        ]
        if actor.is_hr_manager or actor.is_leadership:
            waiting += [
                (r, "signoff")
                for r in leave_repo.list_requests(db, status=LeaveRequestStatus.AWAITING_SIGNOFF.value)
                if actor.id in {u.id for u in self._signers(db, r)}
            ]
        result = []
        for request, stage in sorted(waiting, key=lambda w: w[0].created_at):
            rows, leave_type = leave_repo.list_days(db, request_id=request.id), leave_repo.get_type(db, request.type_id)
            approval, cancellation = stage == "approval", None
            if stage == "cancellation":
                figures = self._cancellation_figures(db, request, rows)
                cancellation = leave_repo.latest_cancellation(db, request_id=request.id)
            else:
                figures = self._current_figures(db, request, rows, today=today)
            if stage == "signoff":
                figures = figures.model_copy(update={"weeks": [], "warnings": []})
            result.append(LeaveApprovalOut(
                **figures.model_dump(), id=request.id, stage=stage, user_id=request.user_id,
                user_name=self._name(db, request.user_id), type_name=leave_type.name, submitted_at=request.created_at,
                reason=None if stage == "signoff" else request.reason,
                paid_reason=leave_repo.get_exception(db, request_id=request.id).reason if stage == "signoff" else None,
                cancellation_reason=cancellation.reason if cancellation else None,
                can_keep_paid=approval and leave_type.is_paid and figures.unpaid_hours > 0
                and bool(self._signers(db, request)),
            ))
        return result

    def list_requests_for_hr(
        self, db: Session, actor_user_id: str, ctx: RequestContext, *, request_status: LeaveRequestStatus | None
    ) -> list[HrLeaveRequestOut]:
        actor = self._get_actor_summary(db, actor_user_id)
        if not actor.is_hr:
            self._deny(db, actor, ctx, "Only HR can view everyone's leave requests.")
        result = []
        for request in leave_repo.list_requests(db, status=request_status.value if request_status else None):
            own = self._request_out(db, request)
            result.append(HrLeaveRequestOut(
                **own.model_dump(include={
                    "id", "status", "start_date", "end_date", "total_hours", "paid_hours", "unpaid_hours",
                    "approver_name", "submitted_at"}),
                user_id=request.user_id, user_name=self._name(db, request.user_id),
                approver_active=request.status not in FOR_APPROVER
                or self._current_approver(db, request) is not None,
            ))
        return result

    def move_waiting_requests(self, db: Session) -> None:
        """
        Pending requests and cancellations go to the person's current approver. A request nobody can sign off
        any more goes back to the approver, who can still approve it with unpaid hours. With no approver left a
        request stays as it is, visible to HR, until someone can take it. Running this twice does no harm.
        """
        waiting = [r for s in {*PENDING, *FOR_APPROVER} for r in leave_repo.list_requests(db, status=s)]
        for request_id in [r.id for r in waiting if self._must_move(db, r)]:
            request = self._locked_request(db, request_id)  # one at a time, in the order the decisions lock
            if not self._must_move(db, request):  # decided meanwhile
                db.commit()
                continue
            rows = leave_repo.list_days(db, request_id=request.id)
            event, ref_id = "leave.requested", request.id
            if request.status == LeaveRequestStatus.CANCELLATION_REQUESTED.value:
                event = "leave.cancellation_requested"
                ref_id = leave_repo.latest_cancellation(db, request_id=request.id).id
            if request.status == LeaveRequestStatus.AWAITING_SIGNOFF.value:
                exception = leave_repo.get_exception(db, request_id=request.id)
                event, ref_id = "leave.signoff_cancelled", exception.id
                db.delete(exception)
                request.status = LeaveRequestStatus.PENDING.value
                self._audit_request(
                    db, None, RequestContext(ip_address="", user_agent=""), event,
                    "Nobody can sign off this leave any more, back to the approver", request, rows)
            approver = self._current_approver(db, request)
            if approver is not None:
                self._waiting_row(db, request).approver_id = approver.id
            db.commit()
            if approver is not None:
                self._publish(
                    db, event, request, identity_contract.get_user_summary(db, request.user_id), rows,
                    recipient_ids=[approver.id], ref_id=ref_id)

    def _must_move(self, db: Session, request: LeaveRequest) -> bool:
        if request.status == LeaveRequestStatus.AWAITING_SIGNOFF.value:
            return not self._signers(db, request)
        if request.status not in FOR_APPROVER:
            return False
        approver = self._current_approver(db, request)
        return approver is not None and approver.id != self._waiting_row(db, request).approver_id


leave_service = LeaveService()


def _on_user_deactivated(e: DomainEvent) -> None:
    leave_service.move_waiting_requests(e.db)


# Module import runs once per process, so this never doubles up (never subscribe in create_app()).
event_bus.subscribe("identity.user_deactivated", _on_user_deactivated)
