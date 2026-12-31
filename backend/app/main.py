from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import init_db
from app.routers import accounts, admin, auth, categories, perks, recurring, summary, transactions
from app.security import (
    SESSION_COOKIE_NAME,
    clear_session_cookie,
    get_current_user,
    get_effective_idle_timeout_seconds,
    is_background_request,
    refresh_session_token,
    set_session_cookie,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.3.0",
    lifespan=lifespan,
    docs_url=None if settings.auth_enforced else "/docs",
    redoc_url=None if settings.auth_enforced else "/redoc",
    openapi_url=None if settings.auth_enforced else "/openapi.json",
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


_NO_SLIDE_AUTH_PATHS = frozenset({
    "/api/auth/status",
    "/api/auth/logout",
    "/api/auth/login",
    "/api/auth/verify-code",
    "/api/auth/request-code",
})


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    if settings.auth_enabled and request.url.path.startswith("/api/"):
        cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
        if cookie_token:
            if response.status_code == 401 and request.url.path not in _NO_SLIDE_AUTH_PATHS:
                clear_session_cookie(response, request)
            elif (
                get_effective_idle_timeout_seconds() > 0
                and response.status_code < 400
                and getattr(request.state, "authenticated_session_valid", False)
                and not is_background_request(request)
                and request.url.path not in _NO_SLIDE_AUTH_PATHS
            ):
                refreshed = refresh_session_token(cookie_token)
                if refreshed:
                    set_session_cookie(response, request, refreshed)

    return response


# Unauthenticated auth & health endpoints
app.include_router(auth.router)


@app.get("/api/health")
def healthcheck():
    return {"status": "ok"}


# Protected financial & admin API endpoints
auth_dependencies = [Depends(get_current_user)]
app.include_router(accounts.router, dependencies=auth_dependencies)
app.include_router(transactions.router, dependencies=auth_dependencies)
app.include_router(categories.router, dependencies=auth_dependencies)
app.include_router(summary.router, dependencies=auth_dependencies)
app.include_router(recurring.router, dependencies=auth_dependencies)
app.include_router(perks.router, dependencies=auth_dependencies)
app.include_router(admin.router)


# Optional single-container SPA static file hosting (used by root Dockerfile / Railway)
def _resolve_static_dir() -> Path | None:
    if settings.static_dir.strip():
        candidate = Path(settings.static_dir.strip()).resolve()
        if candidate.is_dir() and (candidate / "index.html").is_file():
            return candidate
    return None


_static_dir = _resolve_static_dir()
if _static_dir is not None:
    _assets_dir = _static_dir / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")

        rel = full_path.lstrip("/")
        if rel:
            candidate = (_static_dir / rel).resolve()
            try:
                candidate.relative_to(_static_dir)
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass

        return FileResponse(
            _static_dir / "index.html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )
