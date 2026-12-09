"""Authentication, refresh rotation, logout, identity, and delegation routes."""

from __future__ import annotations

import hmac
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response

from app.adapters.config import Settings
from app.adapters.web.deps import AppContainer, get_actor, get_auth_service, get_container
from app.adapters.web.schemas import DelegationRequest, LoginRequest
from app.application.auth_service import AuthService
from app.application.errors import UnauthorizedError
from app.domain.governance import ActorContext

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _issue_session_response(
    *,
    response: Response,
    cfg: Settings,
    jwt_token: str,
    raw_refresh: str,
    actor: ActorContext,
) -> dict[str, Any]:
    """Attach httpOnly refresh + double-submit CSRF cookies and build login/refresh JSON."""
    csrf_val = str(uuid4())
    max_age = cfg.refresh_token_ttl_days * 86400
    response.set_cookie(
        key="refresh_token",
        value=raw_refresh,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite="strict",
        path="/api/v1/auth",
        max_age=max_age,
    )
    response.set_cookie(
        key="csrf_token",
        value=csrf_val,
        httponly=False,
        secure=cfg.cookie_secure,
        samesite="strict",
        path="/api/v1/auth",
        max_age=max_age,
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


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> dict[str, Any]:
    """Authenticate credentials and return short-lived access JWT + rotating refresh cookie."""
    client_ip = request.client.host if request.client else "unknown"
    jwt_token, raw_refresh, actor = auth.login(
        body.username, body.password, client_key=f"{client_ip}:{body.username}"
    )
    return _issue_session_response(
        response=response,
        cfg=container.settings,
        jwt_token=jwt_token,
        raw_refresh=raw_refresh,
        actor=actor,
    )


@router.post("/refresh")
def refresh(
    response: Response,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    container: Annotated[AppContainer, Depends(get_container)],
    refresh_token: Annotated[str | None, Cookie()] = None,
    csrf_token: Annotated[str | None, Cookie()] = None,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> dict[str, Any]:
    """Rotate refresh cookie using double-submit CSRF validation."""
    if not refresh_token:
        raise UnauthorizedError("MISSING_REFRESH_COOKIE", "Refresh cookie missing.")
    if not csrf_token or not x_csrf_token or not hmac.compare_digest(csrf_token, x_csrf_token):
        raise UnauthorizedError("CSRF_VALIDATION_FAILED", "Invalid CSRF token on refresh.")
    jwt_token, new_refresh, actor = auth.refresh_session(refresh_token)
    return _issue_session_response(
        response=response,
        cfg=container.settings,
        jwt_token=jwt_token,
        raw_refresh=new_refresh,
        actor=actor,
    )


@router.post("/logout")
def logout(response: Response) -> dict[str, str]:
    """Clear auth refresh and CSRF cookies."""
    response.delete_cookie("refresh_token", path="/api/v1/auth")
    response.delete_cookie("csrf_token", path="/api/v1/auth")
    return {"status": "logged_out"}


@router.get("/me")
def me(actor: Annotated[ActorContext, Depends(get_actor)]) -> dict[str, Any]:
    """Return authenticated actor metadata."""
    return {
        "id": str(actor.id),
        "username": actor.username,
        "role": actor.role.value,
        "facility_id": str(actor.facility_id) if actor.facility_id else None,
        "region": actor.region,
        "delegated_from_id": str(actor.delegated_from_id) if actor.delegated_from_id else None,
    }


@router.post("/delegate")
def delegate(
    body: DelegationRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> dict[str, Any]:
    """Delegate approval authority (SoD continues to apply across delegation)."""
    auth.set_delegation(actor, body.delegate_to_username)
    return {"delegated_to": body.delegate_to_username}
