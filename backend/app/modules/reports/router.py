from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.identity.contracts import DepartmentCode
from app.modules.identity.models import User
from app.modules.identity.router import get_current_user, get_request_context
from app.modules.identity.service import RequestContext
from app.modules.reports.schemas import CapacityOut, ExportSummaryOut, PlannedActualOut, UtilisationOut
from app.modules.reports.service import report_service

router = APIRouter(tags=["Reports"])


@router.get("/api/reports/capacity", response_model=CapacityOut)
def get_team_capacity(
    start: date = Query(...),
    end: date = Query(...),
    project_id: str | None = Query(default=None, max_length=36),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return report_service.team_capacity(db, actor.id, start, end, project_id, ctx)


@router.get("/api/reports/planned-vs-actual", response_model=PlannedActualOut)
def get_planned_versus_actual(
    project_id: str = Query(..., max_length=36),
    start: date = Query(...),
    end: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return report_service.planned_versus_actual(db, actor.id, project_id, start, end, ctx)


@router.get("/api/reports/utilisation", response_model=UtilisationOut)
def get_utilisation(
    start: date = Query(...),
    end: date = Query(...),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return report_service.utilisation(db, actor.id, start, end, ctx)


@router.get("/api/reports/export/summary", response_model=ExportSummaryOut)
def get_export_summary(
    start: date = Query(...),
    end: date = Query(...),
    department_code: DepartmentCode | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return report_service.export_summary(
        db, actor.id, start, end, department_code.value if department_code else None, ctx)


@router.get("/api/reports/export", response_class=Response)
def export_approved_time_and_leave(
    start: date = Query(...),
    end: date = Query(...),
    department_code: DepartmentCode | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    text = report_service.export_csv(
        db, actor.id, start, end, department_code.value if department_code else None, ctx)
    return Response(
        content=text.encode("utf-8-sig"),  # the mark makes Excel read names in any script
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="approved-time-and-leave_{start}_{end}.csv"',
            "Cache-Control": "no-store",
        },
    )
