"""Authentication, progressive lockout, rotating refresh families, and delegation service."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

import jwt

from app.application.authz import Action, ResourceContext, authorize
from app.application.errors import ForbiddenError, RateLimitedError, UnauthorizedError
from app.application.ports import StoredRefreshToken, SupplyRepositoryPort
from app.application.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_token,
    verify_password,
)
from app.domain.governance import ActorContext
from app.domain.ports.clock import Clock


class AuthService:
    """Stateless authentication and session lifecycle orchestrator."""

    def __init__(
        self,
        repo: SupplyRepositoryPort,
        clock: Clock,
        jwt_secret_key: str,
        ed25519_seed_b64: str,
        access_ttl_minutes: int = 15,
        refresh_ttl_days: int = 7,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._jwt_secret = jwt_secret_key
        self._ed25519_seed = ed25519_seed_b64
        self._access_ttl = access_ttl_minutes
        self._refresh_ttl = refresh_ttl_days

    def login(
        self, username: str, password: str, client_key: str = "global"
    ) -> tuple[str, str, ActorContext]:
        """Verify Argon2id credentials with progressive lockout; issue 15m JWT + refresh token."""
        now = self._clock.now()
        if not self._repo.consume_rate_limit_token(f"login:{client_key}", 20, 0.5, now):
            raise RateLimitedError("LOGIN_RATE_LIMITED", "Too many login attempts; slow down.")

        user = self._repo.get_user_by_username(username.strip())
        if user is None or not user.is_active:
            raise UnauthorizedError("INVALID_CREDENTIALS", "Invalid username or password.")

        if user.locked_until is not None and now < user.locked_until:
            raise RateLimitedError(
                "ACCOUNT_LOCKED",
                "Account temporarily locked after 5 failed attempts; retry in 15 minutes.",
            )

        if not verify_password(password, user.password_hash):
            attempts = user.failed_login_attempts + 1
            locked_until = now + timedelta(minutes=15) if attempts >= 5 else None
            self._repo.update_user_login_state(user.id, attempts, locked_until)
            self._repo.append_audit_entry(
                actor_id=user.id,
                actor_role=user.role.value,
                action="AUTH_LOGIN_FAILED",
                severity="WARNING" if attempts < 5 else "CRITICAL",
                entity_type="USER",
                entity_id=user.id,
                payload_dict={"attempts": attempts, "locked": locked_until is not None},
                now=now,
                ed25519_seed_b64=self._ed25519_seed,
            )
            self._repo.commit()
            if locked_until is not None:
                raise RateLimitedError(
                    "ACCOUNT_LOCKED",
                    "Account locked for 15 minutes after 5 failed attempts.",
                )
            raise UnauthorizedError("INVALID_CREDENTIALS", "Invalid username or password.")

        self._repo.update_user_login_state(user.id, 0, None)
        delegated_from = self._repo.get_delegated_from_user_id(user.id)
        access_jwt = create_access_token(
            user_id=user.id,
            username=user.username,
            role=user.role,
            facility_id=user.facility_id,
            region=user.region,
            delegated_from_id=delegated_from,
            secret_key=self._jwt_secret,
            now=now,
            ttl_minutes=self._access_ttl,
        )
        raw_refresh = generate_refresh_token()
        self._repo.save_refresh_token(
            StoredRefreshToken(
                id=uuid4(),
                family_id=uuid4(),
                user_id=user.id,
                token_hash=hash_token(raw_refresh),
                expires_at=now + timedelta(days=self._refresh_ttl),
                rotated_at=None,
                revoked_at=None,
            )
        )
        self._repo.append_audit_entry(
            actor_id=user.id,
            actor_role=user.role.value,
            action="AUTH_LOGIN_SUCCESS",
            severity="INFO",
            entity_type="USER",
            entity_id=user.id,
            payload_dict={"username": user.username},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        actor = ActorContext(
            id=user.id,
            username=user.username,
            role=user.role,
            facility_id=user.facility_id,
            region=user.region,
            delegated_from_id=delegated_from,
        )
        return access_jwt, raw_refresh, actor

    def refresh_session(self, raw_refresh_token: str) -> tuple[str, str, ActorContext]:
        """Rotate refresh token; revoke entire family if rotated token is replayed."""
        now = self._clock.now()
        token_hash = hash_token(raw_refresh_token)
        stored = self._repo.get_refresh_token_by_hash(token_hash)
        if stored is None:
            raise UnauthorizedError("INVALID_REFRESH_TOKEN", "Refresh token not recognized.")

        if stored.rotated_at is not None or stored.revoked_at is not None:
            # Reuse detection -> revoke entire family immediately!
            self._repo.revoke_refresh_family(stored.family_id, now)
            self._repo.append_audit_entry(
                actor_id=stored.user_id,
                actor_role="SYSTEM",
                action="REFRESH_TOKEN_REUSE_REVOKED_FAMILY",
                severity="CRITICAL",
                entity_type="REFRESH_FAMILY",
                entity_id=stored.family_id,
                payload_dict={"token_id": str(stored.id)},
                now=now,
                ed25519_seed_b64=self._ed25519_seed,
            )
            self._repo.commit()
            raise UnauthorizedError(
                "REFRESH_TOKEN_REUSE_DETECTED",
                "Refresh token replay detected; entire session family revoked.",
            )

        if now >= stored.expires_at:
            raise UnauthorizedError("REFRESH_TOKEN_EXPIRED", "Refresh token expired.")

        user = self._repo.get_user_by_id(stored.user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("USER_INACTIVE", "User account inactive.")

        self._repo.mark_refresh_token_rotated(stored.id, now)
        new_raw = generate_refresh_token()
        self._repo.save_refresh_token(
            StoredRefreshToken(
                id=uuid4(),
                family_id=stored.family_id,
                user_id=user.id,
                token_hash=hash_token(new_raw),
                expires_at=now + timedelta(days=self._refresh_ttl),
                rotated_at=None,
                revoked_at=None,
            )
        )
        delegated_from = self._repo.get_delegated_from_user_id(user.id)
        access_jwt = create_access_token(
            user_id=user.id,
            username=user.username,
            role=user.role,
            facility_id=user.facility_id,
            region=user.region,
            delegated_from_id=delegated_from,
            secret_key=self._jwt_secret,
            now=now,
            ttl_minutes=self._access_ttl,
        )
        self._repo.commit()
        actor = ActorContext(
            id=user.id,
            username=user.username,
            role=user.role,
            facility_id=user.facility_id,
            region=user.region,
            delegated_from_id=delegated_from,
        )
        return access_jwt, new_raw, actor

    def authenticate_jwt(self, bearer_token: str) -> ActorContext:
        """Validate 15m JWT and bind PostgreSQL RLS context."""
        now = self._clock.now()
        try:
            claims = decode_access_token(bearer_token, self._jwt_secret, now)
        except jwt.PyJWTError as exc:
            raise UnauthorizedError(
                "INVALID_ACCESS_TOKEN", f"Invalid or expired JWT: {exc}"
            ) from exc

        user_id = UUID(str(claims["sub"]))
        user = self._repo.get_user_by_id(user_id)
        if user is None or not user.is_active:
            raise UnauthorizedError("USER_INACTIVE", "User account inactive.")
        delegated_from = self._repo.get_delegated_from_user_id(user.id)
        actor = ActorContext(
            id=user.id,
            username=user.username,
            role=user.role,
            facility_id=user.facility_id,
            region=user.region,
            delegated_from_id=delegated_from,
        )
        self._repo.set_rls_context(actor)
        return actor

    def set_delegation(self, actor: ActorContext, delegate_to_username: str | None) -> None:
        """Assign or clear out-of-office approval delegation."""
        authorize(actor, Action.DELEGATE_APPROVAL, ResourceContext(region=actor.region))
        now = self._clock.now()
        target_id: UUID | None = None
        if delegate_to_username:
            target = self._repo.get_user_by_username(delegate_to_username)
            if target is None or target.id == actor.id:
                raise ForbiddenError("INVALID_DELEGATE", "Invalid delegation target user.")
            target_id = target.id
        self._repo.set_user_delegation(actor.id, target_id)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="SET_APPROVAL_DELEGATION",
            severity="INFO",
            entity_type="USER",
            entity_id=actor.id,
            payload_dict={"delegated_to_id": str(target_id) if target_id else None},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
