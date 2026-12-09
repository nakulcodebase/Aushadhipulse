"""FastAPI application factory, middleware, RFC 9457 error handling, and REST routes."""

import contextvars
import hmac
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Generator
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Cookie, Depends, FastAPI, Header, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.config import Settings, get_settings
from app.adapters.pdf.transfer_pdf import TransferGatePassData, render_transfer_gate_pass_pdf
from app.adapters.postgres.models import UserModel
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.postgres.session import create_db_engine, get_session_factory
from app.adapters.runtime import SystemClock
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.adapters.web.schemas import (
    ApproveTransferRequest,
    BreakGlassRequest,
    DelegationRequest,
    LedgerEventRequest,
    LoginRequest,
    ReceiveTransferRequest,
    RecomputeRequest,
    WhatIfRequest,
)
from app.application.auth_service import AuthService
from app.application.authz import Action, ResourceContext, authorize
from app.application.errors import ProblemError, UnauthorizedError
from app.application.supply_service import SupplyService
from app.domain.governance import ActorContext, Role
from app.domain.ports.clock import Clock

_CORRELATION_ID: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
_LOGGER = logging.getLogger("aushadhipulse.api")
_BEARER = HTTPBearer(auto_error=False)


def _sanitized_csv_text(val: str) -> str:
    """Prevent CSV/spreadsheet formula injection on exported text."""
    if val and val[0] in ("=", "+", "-", "@"):
        return f"'{val}"
    return val


def create_app(
    *,
    settings: Settings | None = None,
    engine: Engine | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build configured FastAPI application instance."""
    cfg = settings or get_settings()
    db_engine = engine or create_db_engine(cfg.database_url)
    session_factory: sessionmaker[Session] = get_session_factory(db_engine)
    runtime_clock: Clock = clock or SystemClock()
    solver = HighsMilpSolverAdapter()

    app = FastAPI(
        title="AushadhiPulse API",
        version="1.0.0",
        description="Human-in-the-loop medicine supply intelligence platform",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-CSRF-Token"],
    )

    def _classify_unhandled_error(exc: Exception) -> tuple[str, str]:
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
                "Unable to connect to the database. "
                "Verify DATABASE_URL, SSL mode, and reachability.",
            )
        return (
            "INTERNAL_SERVER_ERROR",
            f"Unexpected server error. Check logs with correlation_id={_CORRELATION_ID.get()}.",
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
                code, detail = _classify_unhandled_error(exc)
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

    def get_repo() -> Generator[SqlAlchemySupplyRepository, None, None]:
        session = session_factory()
        try:
            yield SqlAlchemySupplyRepository(session)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_auth_service(
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    ) -> AuthService:
        return AuthService(
            repo=repo,
            clock=runtime_clock,
            jwt_secret_key=cfg.jwt_secret_key,
            ed25519_seed_b64=cfg.audit_ed25519_private_key_b64,
            access_ttl_minutes=cfg.jwt_access_ttl_minutes,
            refresh_ttl_days=cfg.refresh_token_ttl_days,
        )

    def get_supply_service(
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    ) -> SupplyService:
        return SupplyService(
            repo=repo,
            clock=runtime_clock,
            solver=solver,
            ed25519_seed_b64=cfg.audit_ed25519_private_key_b64,
        )

    def get_actor(
        creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)],
        auth: Annotated[AuthService, Depends(get_auth_service)],
    ) -> ActorContext:
        if creds is None or not creds.credentials:
            raise UnauthorizedError("MISSING_BEARER_TOKEN", "Authorization Bearer token required.")
        return auth.authenticate_jwt(creds.credentials)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        db_status = "ready"
        if db_engine.dialect.name == "sqlite" and os.environ.get("VERCEL"):
            db_status = "sqlite_on_vercel"
        else:
            session = session_factory()
            try:
                user_count = session.scalar(select(func.count()).select_from(UserModel)) or 0
                if user_count == 0:
                    db_status = "empty_unseeded"
            except SQLAlchemyError as exc:
                msg = str(exc).lower()
                if "does not exist" in msg or "no such table" in msg or "undefinedtable" in msg:
                    db_status = "missing_schema"
                else:
                    db_status = "unreachable"
            finally:
                session.close()
        return {
            "status": "ok",
            "service": "aushadhipulse",
            "db_dialect": db_engine.dialect.name,
            "db_status": db_status,
        }

    @app.post("/api/v1/auth/login")
    def login(
        body: LoginRequest,
        request: Request,
        response: Response,
        auth: Annotated[AuthService, Depends(get_auth_service)],
    ) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        jwt_token, raw_refresh, actor = auth.login(
            body.username, body.password, client_key=f"{client_ip}:{body.username}"
        )
        csrf_val = str(uuid4())
        response.set_cookie(
            key="refresh_token",
            value=raw_refresh,
            httponly=True,
            secure=cfg.cookie_secure,
            samesite="strict",
            path="/api/v1/auth",
            max_age=cfg.refresh_token_ttl_days * 86400,
        )
        response.set_cookie(
            key="csrf_token",
            value=csrf_val,
            httponly=False,
            secure=cfg.cookie_secure,
            samesite="strict",
            path="/api/v1/auth",
            max_age=cfg.refresh_token_ttl_days * 86400,
        )
        return {
            "access_token": jwt_token,
            "token_type": "bearer",
            "expires_in": cfg.jwt_access_ttl_minutes * 60,
            "csrf_token": csrf_val,
            "user": {
                "id": str(actor.id),
                "username": actor.username,
                "role": actor.role.value,
                "facility_id": str(actor.facility_id) if actor.facility_id else None,
                "region": actor.region,
            },
        }

    @app.post("/api/v1/auth/refresh")
    def refresh(
        response: Response,
        auth: Annotated[AuthService, Depends(get_auth_service)],
        refresh_token: Annotated[str | None, Cookie()] = None,
        csrf_token: Annotated[str | None, Cookie()] = None,
        x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> dict[str, Any]:
        if not refresh_token:
            raise UnauthorizedError("MISSING_REFRESH_COOKIE", "Refresh cookie missing.")
        if not csrf_token or not x_csrf_token or not hmac.compare_digest(csrf_token, x_csrf_token):
            raise UnauthorizedError("CSRF_VALIDATION_FAILED", "Invalid CSRF token on refresh.")
        jwt_token, new_refresh, actor = auth.refresh_session(refresh_token)
        new_csrf = str(uuid4())
        response.set_cookie(
            key="refresh_token",
            value=new_refresh,
            httponly=True,
            secure=cfg.cookie_secure,
            samesite="strict",
            path="/api/v1/auth",
            max_age=cfg.refresh_token_ttl_days * 86400,
        )
        response.set_cookie(
            key="csrf_token",
            value=new_csrf,
            httponly=False,
            secure=cfg.cookie_secure,
            samesite="strict",
            path="/api/v1/auth",
            max_age=cfg.refresh_token_ttl_days * 86400,
        )
        return {
            "access_token": jwt_token,
            "token_type": "bearer",
            "expires_in": cfg.jwt_access_ttl_minutes * 60,
            "csrf_token": new_csrf,
            "user": {
                "id": str(actor.id),
                "username": actor.username,
                "role": actor.role.value,
                "facility_id": str(actor.facility_id) if actor.facility_id else None,
                "region": actor.region,
            },
        }

    @app.post("/api/v1/auth/logout")
    def logout(response: Response) -> dict[str, str]:
        response.delete_cookie("refresh_token", path="/api/v1/auth")
        response.delete_cookie("csrf_token", path="/api/v1/auth")
        return {"status": "logged_out"}

    @app.get("/api/v1/auth/me")
    def me(actor: Annotated[ActorContext, Depends(get_actor)]) -> dict[str, Any]:
        return {
            "id": str(actor.id),
            "username": actor.username,
            "role": actor.role.value,
            "facility_id": str(actor.facility_id) if actor.facility_id else None,
            "region": actor.region,
            "delegated_from_id": str(actor.delegated_from_id) if actor.delegated_from_id else None,
        }

    @app.post("/api/v1/auth/delegate")
    def delegate(
        body: DelegationRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        auth: Annotated[AuthService, Depends(get_auth_service)],
    ) -> dict[str, Any]:
        auth.set_delegation(actor, body.delegate_to_username)
        return {"delegated_to": body.delegate_to_username}

    @app.get("/api/v1/facilities")
    def list_facilities(
        actor: Annotated[ActorContext, Depends(get_actor)],
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    ) -> list[dict[str, Any]]:
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        facs = repo.list_facilities()
        if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
            facs = tuple(f for f in facs if f.id == actor.facility_id)
        return [
            {
                "id": str(f.id),
                "code": f.code,
                "name": f.name,
                "tier": f.tier.value,
                "region": f.region,
                "has_cold_chain": f.has_cold_chain,
                "is_cold_chain_verified": f.is_cold_chain_verified,
            }
            for f in facs
        ]

    @app.get("/api/v1/medicines")
    def list_medicines(
        actor: Annotated[ActorContext, Depends(get_actor)],
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    ) -> list[dict[str, Any]]:
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        return [
            {
                "id": str(m.id),
                "sku": m.sku,
                "name": m.name,
                "base_unit": m.base_unit,
                "ven_class": m.ven_class.value,
                "requires_cold_chain": m.requires_cold_chain,
                "unit_cost": m.unit_cost,
                "moq_base_units": m.moq_base_units,
            }
            for m in repo.list_medicines()
        ]

    @app.post("/api/v1/fixtures/{fixture_id}/activate")
    def activate_fixture(
        fixture_id: str,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.switch_fixture(actor, fixture_id)

    @app.get("/api/v1/dashboard/summary")
    def dashboard_summary(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        cursor_score: Annotated[float | None, Query()] = None,
        cursor_fac: Annotated[UUID | None, Query()] = None,
        cursor_med: Annotated[UUID | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> dict[str, Any]:
        return svc.get_dashboard_summary(
            actor,
            cursor_score=cursor_score,
            cursor_fac=cursor_fac,
            cursor_med=cursor_med,
            limit=limit,
        )

    @app.get("/api/v1/intelligence/stockouts")
    def stockouts(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        lang: Annotated[str, Query(pattern="^(en|hi)$")] = "en",
    ) -> list[dict[str, Any]]:
        return svc.get_stockouts(actor, lang=lang)

    @app.get("/api/v1/intelligence/expiries")
    def expiries(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> list[dict[str, Any]]:
        return svc.get_expiries(actor)

    @app.post("/api/v1/intelligence/recompute")
    def recompute(
        body: RecomputeRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.recompute_intelligence(actor, force_full=body.force_full)

    @app.post("/api/v1/ledger/events", status_code=201)
    def post_ledger_event(
        body: LedgerEventRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        idem = idempotency_key or str(uuid4())
        return svc.record_ledger_event(
            actor,
            facility_id=body.facility_id,
            medicine_id=body.medicine_id,
            batch_id=body.batch_id,
            movement_type=body.movement_type,
            quantity_delta_base=body.quantity_delta_base,
            reference_id=_sanitized_csv_text(body.reference_id),
            idempotency_key=idem,
            client_occurred_at=body.client_occurred_at,
        )

    @app.get("/api/v1/transfers")
    def list_transfers(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        lang: Annotated[str, Query(pattern="^(en|hi)$")] = "en",
    ) -> list[dict[str, Any]]:
        return svc.list_transfers_view(actor, lang=lang)

    @app.post("/api/v1/transfers/{transfer_id}/step-up")
    def step_up(
        transfer_id: UUID,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.create_step_up_challenge(actor, transfer_id)

    @app.post("/api/v1/transfers/{transfer_id}/approve")
    def approve_transfer_route(
        transfer_id: UUID,
        body: ApproveTransferRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.approve_transfer_action(
            actor,
            transfer_id,
            step_up_code=body.step_up_code,
            webauthn_signature_b64=body.webauthn_signature_b64,
        )

    @app.post("/api/v1/transfers/{transfer_id}/break-glass")
    def break_glass_route(
        transfer_id: UUID,
        body: BreakGlassRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.break_glass_approve_action(
            actor,
            transfer_id,
            cosigner_username=body.cosigner_username,
            cosigner_password=body.cosigner_password,
            reason=body.reason,
        )

    @app.post("/api/v1/transfers/{transfer_id}/donor-confirm")
    def donor_confirm_route(
        transfer_id: UUID,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.donor_confirm_action(actor, transfer_id)

    @app.post("/api/v1/transfers/{transfer_id}/dispatch")
    def dispatch_route(
        transfer_id: UUID,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.dispatch_action(actor, transfer_id)

    @app.post("/api/v1/transfers/{transfer_id}/receive")
    def receive_route(
        transfer_id: UUID,
        body: ReceiveTransferRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.receive_action(actor, transfer_id, body.received_qty_base)

    @app.get("/api/v1/transfers/{transfer_id}/document.pdf")
    def transfer_pdf_route(
        transfer_id: UUID,
        actor: Annotated[ActorContext, Depends(get_actor)],
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> Response:
        found = repo.get_transfer(transfer_id)
        if found is None:
            from app.application.errors import NotFoundError

            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        from_fac = repo.get_facility(prop.from_facility_id)
        to_fac = repo.get_facility(prop.to_facility_id)
        authorize(
            actor,
            Action.VIEW_TRANSFER_DOCUMENT,
            ResourceContext(
                region=from_fac.region if from_fac else None,
                from_facility_id=prop.from_facility_id,
                to_facility_id=prop.to_facility_id,
            ),
        )
        med = repo.get_medicine(prop.medicine_id)
        batch = repo.get_batch(prop.batch_id)
        relay_fac = (
            repo.get_facility(prop.via_relay_facility_id) if prop.via_relay_facility_id else None
        )
        proposer = repo.get_user_by_id(prop.proposed_by)
        approver = repo.get_user_by_id(prop.approved_by) if prop.approved_by else None
        cosigner = (
            repo.get_user_by_id(prop.break_glass_cosigner_id)
            if prop.break_glass_cosigner_id
            else None
        )
        ev_raw = json.loads(ev_json) if ev_json else {}
        narrative = svc._render_narrative_from_json(ev_raw, "en")
        pdf_bytes = render_transfer_gate_pass_pdf(
            TransferGatePassData(
                proposal_id=str(prop.id),
                status=prop.status.value,
                medicine_sku=med.sku if med else "",
                medicine_name=med.name if med else "",
                ven_class=prop.ven_class.value,
                from_facility_code=from_fac.code if from_fac else "",
                from_facility_name=from_fac.name if from_fac else "",
                via_relay_code=relay_fac.code if relay_fac else None,
                to_facility_code=to_fac.code if to_fac else "",
                to_facility_name=to_fac.name if to_fac else "",
                batch_number=batch.batch_number if batch else "",
                expiry_date=batch.expiry_date.isoformat() if batch else "",
                quantity_display=med.format_quantity(prop.quantity_base)
                if med
                else str(prop.quantity_base),
                source_stock_version=prop.source_stock_version,
                proposed_by=proposer.username if proposer else str(prop.proposed_by),
                approved_by=approver.username if approver else None,
                is_break_glass=prop.is_break_glass,
                break_glass_cosigner=cosigner.username if cosigner else None,
                narrative_summary=narrative or "Approved inter-facility redistribution.",
                generated_at=runtime_clock.now().isoformat(),
            )
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="transfer-{prop.id}.pdf"'},
        )

    @app.get("/api/v1/procurement")
    def list_procurement(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> list[dict[str, Any]]:
        return svc.list_procurement_view(actor)

    @app.post("/api/v1/procurement/{procurement_id}/approve")
    def approve_procurement_route(
        procurement_id: UUID,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.approve_procurement_action(actor, procurement_id)

    @app.post("/api/v1/simulator/what-if")
    def what_if_route(
        body: WhatIfRequest,
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.run_what_if(actor, body.outbreak_surge_pct, body.lead_time_delay_days)

    @app.get("/api/v1/audit-logs")
    def list_audit_logs(
        actor: Annotated[ActorContext, Depends(get_actor)],
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    ) -> list[dict[str, Any]]:
        authorize(actor, Action.VERIFY_AUDIT, ResourceContext(region=actor.region))
        return [
            {
                "sequence_num": r.sequence_num,
                "actor_id": str(r.actor_id) if r.actor_id else None,
                "actor_role": r.actor_role,
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": str(r.entity_id),
                "entry_hash": r.entry_hash,
                "created_at": r.created_at.isoformat(),
            }
            for r in repo.list_audit_entries()
        ]

    @app.get("/api/v1/audit-logs/verify")
    def verify_audit_route(
        actor: Annotated[ActorContext, Depends(get_actor)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
    ) -> dict[str, Any]:
        return svc.verify_audit_integrity(actor)

    def _run_nightly_cron(
        repo: SqlAlchemySupplyRepository,
        svc: SupplyService,
        authorization: str | None,
    ) -> dict[str, Any]:
        expected = f"Bearer {cfg.cron_secret}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise UnauthorizedError("CRON_UNAUTHORIZED", "Invalid cron bearer token.")
        system_actor = ActorContext(
            id=UUID("00000000-0000-0000-0000-000000000099"),
            username="cron_system",
            role=Role.REGIONAL_APPROVER,
            facility_id=None,
            region="SHIVPURI"
            if repo.get_active_fixture_id() == "operational_multibatch"
            else "DIST-1",
        )
        res = svc.recompute_intelligence(system_actor, force_full=False)
        return {"cron": "nightly", **res}

    @app.get("/api/cron/nightly")
    def nightly_cron_get(
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        return _run_nightly_cron(repo, svc, authorization)

    @app.post("/api/cron/nightly")
    def nightly_cron_post(
        repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
        svc: Annotated[SupplyService, Depends(get_supply_service)],
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        return _run_nightly_cron(repo, svc, authorization)

    return app
