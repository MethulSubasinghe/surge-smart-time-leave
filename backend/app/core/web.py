"""Single-container hosting (Heroku): webhook-only host gate, HTTPS redirect, HSTS and the built React app."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import Settings
from app.demo.webhook_gateway import ALLOWED as WEBHOOK_PATHS

# The Vite build has no inline script or style; fonts come from Google Fonts, the logo and favicon from surge.global.
SPA_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https://surge.global; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
)


class HashedAssets(StaticFiles):
    """Vite puts a content hash in every /assets file name, so a file never changes once deployed."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def install_web(app: FastAPI, settings: Settings) -> None:
    """Call after the API routers: the SPA catch-all route must be registered last."""
    webhook_hosts = {h.strip().lower() for h in settings.webhook_hosts.split(",") if h.strip()}
    production = settings.environment.lower() == "production"

    @app.middleware("http")
    async def hosting_gate(request: Request, call_next):
        host = request.headers.get("host", "").split(":")[0].lower()
        if host in webhook_hosts and (request.method != "POST" or request.url.path not in WEBHOOK_PATHS):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # The Heroku router (over)writes X-Forwarded-Proto; redirecting is left to the app.
        if production and request.headers.get("x-forwarded-proto") == "http":
            return RedirectResponse(str(request.url.replace(scheme="https", port=None)), status_code=308)
        response = await call_next(request)
        if production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    if not settings.frontend_dist_dir:
        return
    dist = Path(settings.frontend_dist_dir).resolve()
    if not (dist / "index.html").is_file():
        return
    app.mount("/assets", HashedAssets(directory=dist / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def spa(path: str):
        if path == "api" or path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        file = (dist / path).resolve()
        # root files such as /surge-favicon.svg; blocks ../ escapes; index.html only via the fallback (CSP + no-cache)
        if file != dist / "index.html" and file.is_file() and file.is_relative_to(dist):
            return FileResponse(file)
        # no-cache so a new deploy's hashed asset names are picked up straight away
        return FileResponse(
            dist / "index.html", headers={"Content-Security-Policy": SPA_CSP, "Cache-Control": "no-cache"}
        )
