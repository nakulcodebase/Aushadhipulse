"""Application-layer port protocols keeping application independent of adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from app.application.audit import AuditCheckpointView, AuditRecordView
from app.domain.governance import ActorContext, ProcurementStatus, Role, TransferProposal
from app.domain.ledger import InventoryBatch, LedgerEvent, StockPosition
from app.domain.master_data import Facility, Medicine
from app.domain.optimizer import RelayCorridor, TransportLane, VehicleRouteSpec


@dataclass(frozen=True)
class StoredUser:
    """User account projection returned by UserRepositoryPort."""

    id: UUID
    username: str
    display_name: str
    password_hash: str
    role: Role
    facility_id: UUID | None
    region: str
    failed_login_attempts: int
    locked_until: datetime | None
    delegated_to_id: UUID | None
    webauthn_public_key_pem: str | None
    is_active: bool


@dataclass(frozen=True)
class StoredRefreshToken:
    """Persisted refresh token record."""

    id: UUID
    family_id: UUID
    user_id: UUID
    token_hash: str
    expires_at: datetime
    rotated_at: datetime | None
    revoked_at: datetime | None


@dataclass(frozen=True)
class StoredStepUpChallenge:
    """Persisted proposal-bound step-up challenge."""

    id: UUID
    proposal_id: UUID
    actor_id: UUID
    challenge_digest: str
    code_hash: str
    expires_at: datetime
    consumed_at: datetime | None


@dataclass(frozen=True)
class StoredProcurementProposal:
    """Persisted procurement recommendation."""

    id: UUID
    fixture_id: str
    facility_id: UUID
    medicine_id: UUID
    recommended_qty_base: int
    inbound_transfer_offset: int
    total_cost: float
    savings_inr: float
    status: ProcurementStatus
    source_stock_version: int
    proposed_by: UUID
    approved_by: UUID | None
    evidence_json: str


@dataclass(frozen=True)
class RiskSummaryRow:
    """Materialized risk summary row for keyset-paginated dashboard & stockouts."""

    fixture_id: str
    facility_id: UUID
    medicine_id: UUID
    facility_code: str
    facility_name: str
    medicine_sku: str
    medicine_name: str
    ven_class: str
    on_hand_base: int
    daily_demand_p50: float
    dos_p10: float
    dos_p50: float
    dos_p90: float
    stockout_probability: float
    risk_level: str
    risk_score: float
    projected_wastage_units: float
    projected_wastage_inr: float
    confidence: float
    outbound_frozen: bool
    evidence_json: str


class SupplyRepositoryPort(Protocol):
    """Repository port implemented by SQLAlchemy PostgreSQL/SQLite adapter."""

    def set_rls_context(self, actor: ActorContext | None) -> None: ...
    def commit(self) -> None: ...
    def get_active_fixture_id(self) -> str: ...
    def set_active_fixture_id(self, fixture_id: str, now: datetime) -> None: ...

    # Auth & rate limit
    def get_user_by_username(self, username: str) -> StoredUser | None: ...
    def get_user_by_id(self, user_id: UUID) -> StoredUser | None: ...
    def get_delegated_from_user_id(self, delegate_user_id: UUID) -> UUID | None: ...
    def update_user_login_state(
        self, user_id: UUID, failed_attempts: int, locked_until: datetime | None
    ) -> None: ...
    def set_user_delegation(self, user_id: UUID, delegated_to_id: UUID | None) -> None: ...
    def save_refresh_token(self, token: StoredRefreshToken) -> None: ...
    def get_refresh_token_by_hash(self, token_hash: str) -> StoredRefreshToken | None: ...
    def mark_refresh_token_rotated(self, token_id: UUID, now: datetime) -> None: ...
    def revoke_refresh_family(self, family_id: UUID, now: datetime) -> None: ...
    def save_step_up_challenge(self, ch: StoredStepUpChallenge) -> None: ...
    def get_latest_step_up_challenge(
        self, proposal_id: UUID, actor_id: UUID
    ) -> StoredStepUpChallenge | None: ...
    def consume_step_up_challenge(self, challenge_id: UUID, now: datetime) -> None: ...
    def consume_rate_limit_token(
        self, bucket_key: str, capacity: int, refill_per_sec: float, now: datetime
    ) -> bool: ...

    # Idempotency
    def get_idempotency_response(self, key: str, endpoint: str) -> tuple[int, str] | None: ...
    def save_idempotency_response(
        self, key: str, endpoint: str, status_code: int, response_json: str, now: datetime
    ) -> None: ...

    # Master data & inventory
    def list_facilities(self) -> tuple[Facility, ...]: ...
    def get_facility(self, facility_id: UUID) -> Facility | None: ...
    def list_medicines(self) -> tuple[Medicine, ...]: ...
    def get_medicine(self, medicine_id: UUID) -> Medicine | None: ...
    def save_medicine(self, medicine: Medicine) -> None: ...
    def list_lanes(self) -> tuple[TransportLane, ...]: ...
    def list_relay_corridors(self) -> tuple[RelayCorridor, ...]: ...
    def list_routes(self) -> tuple[VehicleRouteSpec, ...]: ...
    def get_stock_position(self, facility_id: UUID, medicine_id: UUID) -> StockPosition | None: ...
    def get_position_meta(
        self, facility_id: UUID, medicine_id: UUID
    ) -> tuple[float, int, float, bool]: ...
    def save_stock_position(
        self,
        pos: StockPosition,
        daily_demand: float,
        safety_stock: int,
        confidence: float,
        is_dirty: bool,
    ) -> None: ...
    def list_batches(self, facility_id: UUID, medicine_id: UUID) -> tuple[InventoryBatch, ...]: ...
    def get_batch(self, batch_id: UUID) -> InventoryBatch | None: ...
    def save_batch(self, batch: InventoryBatch) -> None: ...
    def append_ledger_event(self, event: LedgerEvent) -> None: ...

    # Read models & proposals
    def list_risk_summaries(
        self,
        fixture_id: str,
        facility_id_filter: UUID | None,
        cursor_score: float | None,
        cursor_fac: UUID | None,
        cursor_med: UUID | None,
        limit: int,
    ) -> tuple[RiskSummaryRow, ...]: ...
    def replace_risk_summaries(self, fixture_id: str, rows: tuple[RiskSummaryRow, ...]) -> None: ...

    def list_transfers(self, fixture_id: str) -> tuple[tuple[TransferProposal, str], ...]: ...
    def get_transfer(self, transfer_id: UUID) -> tuple[TransferProposal, str] | None: ...
    def save_transfer(
        self, proposal: TransferProposal, evidence_json: str, now: datetime
    ) -> None: ...
    def list_procurement(self, fixture_id: str) -> tuple[StoredProcurementProposal, ...]: ...
    def get_procurement(self, procurement_id: UUID) -> StoredProcurementProposal | None: ...
    def save_procurement(self, proc: StoredProcurementProposal) -> None: ...

    # Audit
    def append_audit_entry(
        self,
        *,
        actor_id: UUID | None,
        actor_role: str,
        action: str,
        severity: str,
        entity_type: str,
        entity_id: UUID,
        payload_dict: dict[str, Any],
        now: datetime,
        ed25519_seed_b64: str,
    ) -> AuditRecordView: ...
    def list_audit_entries(self) -> tuple[AuditRecordView, ...]: ...
    def get_latest_audit_checkpoint(self) -> AuditCheckpointView | None: ...

    # Fixture reset
    def load_fixture_into_db(self, fixture_id: str) -> None: ...
