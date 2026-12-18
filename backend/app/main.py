from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine, ensure_schema_columns
from app.modules.identity import models as _identity_models  # noqa: F401
from app.modules.identity.router import router as identity_router
from app.modules.identity.service import identity_service
from app.modules.integrations import models as _integrations_models  # noqa: F401
from app.modules.integrations.router import router as integrations_router
from app.modules.integrations.service import integrations_service
from app.modules.projects import models as _projects_models  # noqa: F401
from app.modules.projects.router import router as projects_router
from app.modules.projects.service import project_service
from app.modules.timesheets import models as _timesheets_models  # noqa: F401
from app.modules.timesheets.router import router as timesheets_router
from app.modules.timesheets.service import timesheet_service
from app.seed import seed_surge_organization


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns(engine)
    db = SessionLocal()
    try:
        if settings.seed_demo_data:
            seed_surge_organization(db)
        integrations_service.bootstrap_connections_from_env(db)
    finally:
        db.close()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0-part1",
        description="Modular Monolith API for Surge Global — Part 1: Identity, Hierarchy, Security & Account Portals",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    @app.get("/api/health", tags=["System"])
    def health_check():
        return {
            "status": "ok",
            "architecture": "modular_monolith",
            "modules_loaded": ["identity", "integrations", "projects", "timesheets"],
            "environment": settings.environment,
        }

    # Wire vertical domain modules & org-level worktool provisioning/deprovisioning callbacks
    identity_service.register_org_worktool_provisioner(integrations_service.provision_org_memberships)
    identity_service.register_org_worktool_deprovisioner(
        integrations_service.deprovision_org_memberships
    )
    identity_service.register_user_deactivated_cleanup(project_service.revoke_all_for_terminated_user)
    identity_service.register_user_deactivated_cleanup(integrations_service.cleanup_user_integrations)
    identity_service.register_user_deactivated_cleanup(timesheet_service.cleanup_user_timesheets)
    app.include_router(identity_router)
    app.include_router(integrations_router)
    app.include_router(projects_router)
    app.include_router(timesheets_router)

    return app


app = create_app()
