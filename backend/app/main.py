from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import check_production_settings, get_settings
from app.core.database import Base, SessionLocal, engine
from app.core.dates import business_today
from app.core.web import install_web
from app.modules.identity import models as _identity_models  # noqa: F401
from app.modules.identity.router import router as identity_router
from app.modules.integrations import models as _integrations_models  # noqa: F401
from app.modules.integrations.router import router as integrations_router
from app.modules.leave import models as _leave_models  # noqa: F401
from app.modules.leave.router import router as leave_router
from app.modules.notifications import models as _notifications_models  # noqa: F401
from app.modules.notifications.router import router as notifications_router
from app.modules.projects import models as _projects_models  # noqa: F401
from app.modules.projects.router import router as projects_router
from app.modules.reports.router import router as reports_router
from app.modules.timesheets import models as _timesheets_models  # noqa: F401
from app.modules.timesheets.router import router as timesheets_router
from app.seed import seed_demo_world, seed_leave_defaults, seed_surge_organization


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    check_production_settings(settings)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_leave_defaults(db, business_today())
        if settings.seed_demo_data:
            seed_surge_organization(db)
            seed_demo_world(db)
    finally:
        db.close()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    # The interactive API docs stay off on a public production host
    docs_off = settings.environment.lower() == "production"
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0-part1",
        description="Modular Monolith API for Surge Smart Time & Leave",
        lifespan=lifespan,
        docs_url=None if docs_off else "/docs",
        redoc_url=None if docs_off else "/redoc",
        openapi_url=None if docs_off else "/openapi.json",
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
            "modules_loaded": ["identity", "projects", "integrations", "timesheets", "leave", "notifications", "reports"],
            "environment": settings.environment,
        }

    # Wire vertical domain modules
    app.include_router(identity_router)
    app.include_router(projects_router)
    app.include_router(integrations_router)
    app.include_router(timesheets_router)
    app.include_router(leave_router)
    app.include_router(notifications_router)
    app.include_router(reports_router)

    install_web(app, settings)  # last: the SPA catch-all must follow the API routes
    return app


app = create_app()
