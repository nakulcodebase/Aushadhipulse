"""FastAPI dependency wiring container stored cleanly on app.state."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.config import Settings
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.application.auth_service import AuthService
from app.application.errors import UnauthorizedError
from app.application.supply_service import SupplyService
from app.domain.governance import ActorContext
from app.domain.ports.clock import Clock

_BEARER = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AppContainer:
    """Explicit runtime dependency container attached to FastAPI app state."""

    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    clock: Clock
    solver: HighsMilpSolverAdapter


def get_container(request: Request) -> AppContainer:
    """Retrieve the typed application container from FastAPI state."""
    container = getattr(request.app.state, "container", None)
    if not isinstance(container, AppContainer):
        raise RuntimeError("Application dependency container is not initialized.")
    return container


def get_repo(
    container: Annotated[AppContainer, Depends(get_container)],
) -> Generator[SqlAlchemySupplyRepository, None, None]:
    """Yield request-scoped SQLAlchemy repository with guaranteed rollback/close."""
    session = container.session_factory()
    try:
        yield SqlAlchemySupplyRepository(session)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_auth_service(
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> AuthService:
    """Construct AuthService bound to the current DB session."""
    cfg = container.settings
    return AuthService(
        repo=repo,
        clock=container.clock,
        jwt_secret_key=cfg.jwt_secret_key,
        ed25519_seed_b64=cfg.audit_ed25519_private_key_b64,
        access_ttl_minutes=cfg.jwt_access_ttl_minutes,
        refresh_ttl_days=cfg.refresh_token_ttl_days,
    )


def get_supply_service(
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> SupplyService:
    """Construct SupplyService bound to the current DB session and solver."""
    return SupplyService(
        repo=repo,
        clock=container.clock,
        solver=container.solver,
        ed25519_seed_b64=container.settings.audit_ed25519_private_key_b64,
    )


def get_actor(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_BEARER)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> ActorContext:
    """Validate Bearer JWT and return immutable ActorContext."""
    if creds is None or not creds.credentials:
        raise UnauthorizedError("MISSING_BEARER_TOKEN", "Authorization Bearer token required.")
    return auth.authenticate_jwt(creds.credentials)
