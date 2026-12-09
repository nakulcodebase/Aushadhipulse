"""FastAPI application factory, security middleware, and RFC 9457 error handling."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError

from app.adapters.config import Settings, get_settings
from app.adapters.postgres.session import create_db_engine, get_session_factory
from app.adapters.runtime import SystemClock
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.adapters.web.deps import AppContainer
from app.adapters.web.routes_auth import router as auth_router
from app.adapters.web.routes_supply import router as supply_router
from app.application.errors import ProblemError
from app.domain.ports.clock import Clock

_CORRELATION_ID: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
_LOGGER = logging.getLogger("aushadhipulse.api")


def _classify_unhandled_error(db_engine: Engine, exc: Exception) -> tuple[str, str]:
    """Map unexpected DB/runtime exceptions to safe, non-leaking RFC 9457 details."""
    msg = str(exc).lower()
    if db_engine.dialect.name == "sqlite" and os.environ.get("VERCEL"):
        return (
            "DATABASE_NOT_CONFIGURED",
            "DATABASE_URL is not set on Vercel. Provision PostgreSQL, set DATABASE_URL, "
            "and run alembic upgrade head + scripts/seed.py.",
        )
    if isinstance(exc, (ProgrammingError, SQLAlchemyError)) and (
        "does not exist" in msg or "no such table" in msg or "undefinedtable" in msg
    ):
        return (
            "DATABASE_SCHEMA_MISSING",
            "Database schema is not initialized. Run 'alembic upgrade head' and "
            "'python scripts/seed.py' against DIRECT_DATABASE_URL.",
        )
    if isinstance(exc, OperationalError):
        return (
            "DATABASE_CONNECTION_FAILED",
            "Unable to connect to the database. Verify DATABASE_URL, SSL mode, and reachability.",
        )
    return (
        "INTERNAL_SERVER_ERROR",
        f"Unexpected server error. Check logs with correlation_id={_CORRELATION_ID.get()}.",
    )


def create_app(
    *,
    settings: Settings | None = None,
    engine: Engine | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build configured FastAPI application instance with modular routers and middleware."""
    cfg = settings or get_settings()
    db_engine = engine or create_db_engine(cfg.database_url)
    container = AppContainer(
        settings=cfg,
        engine=db_engine,
        session_factory=get_session_factory(db_engine),
        clock=clock or SystemClock(),
        solver=HighsMilpSolverAdapter(),
    )

    app = FastAPI(
        title="AushadhiPulse API",
        version="1.0.0",
        description="Human-in-the-loop medicine supply intelligence platform",
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def security_and_logging_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        corr_id = request.headers.get("X-Correlation-ID") or str(uuid4())
        token = _CORRELATION_ID.set(corr_id)
        t0 = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                _LOGGER.exception("Unhandled server exception (correlation_id=%s)", corr_id)
                code, detail = _classify_unhandled_error(db_engine, exc)
                response = JSONResponse(
                    status_code=500,
                    media_type="application/problem+json",
                    content={
                        "type": f"https://aushadhipulse.org/problems/{code.lower()}",
                        "title": "Internal Server Error",
                        "status": 500,
                        "detail": detail,
                        "code": code,
                        "instance": str(request.url.path),
                        "correlation_id": corr_id,
                    },
                )
        finally:
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            _LOGGER.info(
                json.dumps(
                    {
                        "correlation_id": corr_id,
                        "method": request.method,
                        "path": request.url.path,
                        "duration_ms": dur_ms,
                    }
                )
            )
            _CORRELATION_ID.reset(token)
        response.headers["X-Correlation-ID"] = corr_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; frame-ancestors 'none'"
        )
        if cfg.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.exception_handler(ProblemError)
    async def problem_exception_handler(request: Request, exc: ProblemError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status,
            media_type="application/problem+json",
            content={
                "type": exc.problem_type,
                "title": exc.title,
                "status": exc.status,
                "detail": exc.detail,
                "code": exc.code,
                "instance": str(request.url.path),
                "correlation_id": _CORRELATION_ID.get(),
            },
        )

    app.include_router(auth_router)
    app.include_router(supply_router)
    return app
