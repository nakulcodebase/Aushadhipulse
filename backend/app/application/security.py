"""Argon2id password hashing, 15m JWTs, rotating refresh tokens, and proposal step-up."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from app.domain.governance import Role

# Blueprint §8.1: Argon2id (m=65536, t=3, p=4)
_PASSWORD_HASHER = PasswordHasher(memory_cost=65536, time_cost=3, parallelism=4)


def hash_password(plain_password: str) -> str:
    """Hash password using Argon2id (m=65536, t=3, p=4)."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify password against Argon2id hash in constant time."""
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


def create_access_token(
    *,
    user_id: UUID,
    username: str,
    role: Role,
    facility_id: UUID | None,
    region: str,
    delegated_from_id: UUID | None,
    secret_key: str,
    now: datetime,
    ttl_minutes: int = 15,
) -> str:
    """Issue a short-lived 15-minute JWT access token."""
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "username": username,
        "role": role.value,
        "facility_id": str(facility_id) if facility_id is not None else None,
        "region": region,
        "delegated_from_id": str(delegated_from_id) if delegated_from_id is not None else None,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(payload, secret_key, algorithm="HS256")


def decode_access_token(token: str, secret_key: str, now: datetime) -> dict[str, Any]:
    """Decode and validate an access JWT against current injected clock time."""
    decoded = jwt.decode(
        token,
        secret_key,
        algorithms=["HS256"],
        options={"verify_exp": False},
    )
    exp = int(decoded.get("exp", 0))
    if int(now.timestamp()) >= exp:
        raise jwt.ExpiredSignatureError("Access token expired.")
    return dict(decoded)


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_token(raw_token: str) -> str:
    """Hash opaque refresh token or approval code with SHA-256 before DB persistence."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_proposal_challenge_digest(
    proposal_id: UUID,
    quantity_base: int,
    source_stock_version: int,
) -> str:
    """Compute proposal-bound step-up challenge: SHA256(proposal_id || qty || stock_version)."""
    raw = f"{proposal_id}|{quantity_base}|{source_stock_version}".encode()
    return hashlib.sha256(raw).hexdigest()


def generate_single_use_approval_code() -> str:
    """Generate 8-char alphanumeric single-use in-app/authenticator approval code (Erratum #4)."""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def verify_constant_time(expected_hash: str, provided_code: str) -> bool:
    """Constant-time hash comparison for single-use step-up codes."""
    candidate_hash = hash_token(provided_code.strip().upper())
    return hmac.compare_digest(expected_hash, candidate_hash)


def verify_webauthn_p256_assertion(
    public_key_pem: str,
    challenge_digest_hex: str,
    signature_b64: str,
) -> bool:
    """Verify ECDSA P-256 assertion over proposal-bound challenge digest."""
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    try:
        pub = load_pem_public_key(public_key_pem.encode("utf-8"))
        if not isinstance(pub, ec.EllipticCurvePublicKey):
            return False
        sig = base64.urlsafe_b64decode(signature_b64 + "==")
        pub.verify(sig, challenge_digest_hex.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False
