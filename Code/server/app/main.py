import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.database import Base, make_engine
from app.errors import DomainError
from app.routers import admin as admin_router
from app.routers import audit as audit_router
from app.routers import auth as auth_router
from app.routers import children as children_router
from app.routers import commands as commands_router
from app.routers import devices as devices_router
from app.routers import enroll as enroll_router
from app.routers import events as events_router
from app.routers import heartbeat as heartbeat_router
from app.routers import policy as policy_router
from app.routers import requests as requests_router
from app.routers import reports as reports_router
from app.routers import ws as ws_router
from app.realtime import ConnectionHub
from app.web_mount import mount_dashboard
from app.services.auth_service import LoginRateLimiter
from app.services.retention_service import retention_loop
from app.security import fieldcrypt
from app.security.signing import load_private_key


def _error(status: int, error_code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error_code": error_code, "message": message})


@asynccontextmanager
async def _lifespan(app: FastAPI):
    task = asyncio.create_task(retention_loop(app.state.SessionLocal, app.state.settings.retention_days))
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _add_missing_columns(engine) -> None:
    """create_all never alters tables: add the one column later versions need to an older database."""
    from sqlalchemy import inspect, text

    from sqlalchemy.exc import OperationalError

    if "role" not in {c["name"] for c in inspect(engine).get_columns("parents")}:
        try:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE parents ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'parent'"))
        except OperationalError:  # another worker added it first
            if "role" not in {c["name"] for c in inspect(engine).get_columns("parents")}:
                raise


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="OGK Server", lifespan=_lifespan)
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.state.SessionLocal = sessionmaker(bind=app.state.engine, expire_on_commit=False)
    Base.metadata.create_all(app.state.engine)
    _add_missing_columns(app.state.engine)
    try:
        app.state.private_key = load_private_key(settings)
        fieldcrypt.set_key(fieldcrypt.load_data_key(settings, app.state.engine))
    except BaseException:
        app.state.engine.dispose()  # refuse to start without leaking the pool
        raise
    app.state.login_limiter = LoginRateLimiter(settings.login_rate_limit)
    app.state.register_limiter = LoginRateLimiter(settings.login_rate_limit)
    app.state.hub = ConnectionHub()  # in-process: the Server runs a single worker

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError):
        return _error(exc.status, exc.error_code, exc.message)

    _http_codes = {401: "NOT_AUTHENTICATED", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = _http_codes.get(exc.status_code, f"HTTP_{exc.status_code}")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        parts = [
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        ]
        return _error(422, "VALIDATION_ERROR", "; ".join(parts) or "Invalid request")

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        return _error(500, "INTERNAL_ERROR", "Internal server error")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    app.include_router(auth_router.router)
    app.include_router(children_router.router)
    app.include_router(enroll_router.router)
    app.include_router(devices_router.router)
    app.include_router(policy_router.router)
    app.include_router(commands_router.router)
    app.include_router(heartbeat_router.router)
    app.include_router(events_router.router)
    app.include_router(requests_router.router)
    app.include_router(reports_router.router)
    app.include_router(audit_router.router)
    app.include_router(admin_router.router)
    app.include_router(ws_router.router)
    mount_dashboard(app)

    return app
