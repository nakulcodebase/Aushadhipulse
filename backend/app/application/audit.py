"""Tamper-evident canonical SHA-256 hash-chained audit log with Ed25519 checkpoints."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

GENESIS_HASH = "0" * 64


@dataclass(frozen=True)
class AuditRecordView:
    """Immutable snapshot of an audit log row for hash verification."""

    sequence_num: int
    actor_id: UUID | None
    actor_role: str
    action: str
    entity_type: str
    entity_id: UUID
    payload_json: str
    payload_hash: str
    prev_hash: str
    entry_hash: str
    created_at: datetime


@dataclass(frozen=True)
class AuditCheckpointView:
    """Signed Ed25519 checkpoint over the latest sequence number and entry hash."""

    sequence_num: int
    entry_hash: str
    signature_b64: str
    public_key_b64: str


def canonicalize_payload(payload: dict[str, Any]) -> str:
    """Canonical JSON serialization with sorted keys and compact separators."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_payload_hash(canonical_json: str) -> str:
    """Compute SHA-256 hex digest of canonical payload JSON."""
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def compute_entry_hash(
    *,
    prev_hash: str,
    sequence_num: int,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: UUID,
    payload_hash: str,
) -> str:
    """Compute chained SHA-256 digest linking previous entry hash and record fields."""
    material = "|".join(
        [
            prev_hash,
            str(sequence_num),
            str(actor_id) if actor_id is not None else "SYSTEM",
            actor_role,
            action,
            entity_type,
            str(entity_id),
            payload_hash,
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def sign_checkpoint(sequence_num: int, entry_hash: str, seed_b64: str) -> tuple[str, str]:
    """Sign (sequence_num|entry_hash) with Ed25519 key (returns signature_b64, public_key_b64)."""
    raw_seed = base64.b64decode(seed_b64)
    if len(raw_seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes")
    priv = Ed25519PrivateKey.from_private_bytes(raw_seed)
    pub_bytes = priv.public_key().public_bytes_raw()
    msg = f"{sequence_num}|{entry_hash}".encode()
    sig = priv.sign(msg)
    return base64.b64encode(sig).decode("ascii"), base64.b64encode(pub_bytes).decode("ascii")


def verify_checkpoint_signature(checkpoint: AuditCheckpointView) -> bool:
    """Verify Ed25519 signature of an audit checkpoint."""
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(checkpoint.public_key_b64))
        sig = base64.b64decode(checkpoint.signature_b64)
        msg = f"{checkpoint.sequence_num}|{checkpoint.entry_hash}".encode()
        pub.verify(sig, msg)
        return True
    except (InvalidSignature, ValueError):
        return False


def verify_audit_chain(
    entries: tuple[AuditRecordView, ...],
    latest_checkpoint: AuditCheckpointView | None = None,
) -> tuple[bool, str | None]:
    """Recompute every SHA-256 entry hash and verify Ed25519 checkpoint integrity."""
    expected_prev = GENESIS_HASH
    expected_seq = 1

    for row in entries:
        if row.sequence_num != expected_seq:
            return False, f"SEQUENCE_GAP_AT_{expected_seq}"
        if row.prev_hash != expected_prev:
            return False, f"PREV_HASH_MISMATCH_AT_SEQ_{row.sequence_num}"
        recomputed_payload_hash = compute_payload_hash(row.payload_json)
        if recomputed_payload_hash != row.payload_hash:
            return False, f"PAYLOAD_TAMPERED_AT_SEQ_{row.sequence_num}"
        recomputed_entry = compute_entry_hash(
            prev_hash=row.prev_hash,
            sequence_num=row.sequence_num,
            actor_id=row.actor_id,
            actor_role=row.actor_role,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            payload_hash=row.payload_hash,
        )
        if recomputed_entry != row.entry_hash:
            return False, f"ENTRY_HASH_TAMPERED_AT_SEQ_{row.sequence_num}"
        expected_prev = row.entry_hash
        expected_seq += 1

    if latest_checkpoint is not None:
        if not verify_checkpoint_signature(latest_checkpoint):
            return False, "CHECKPOINT_ED25519_SIGNATURE_INVALID"
        if entries:
            last = entries[-1]
            if (
                latest_checkpoint.sequence_num != last.sequence_num
                or latest_checkpoint.entry_hash != last.entry_hash
            ):
                return False, "CHECKPOINT_HEAD_MISMATCH"

    return True, None
