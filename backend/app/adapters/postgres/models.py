"""SQLAlchemy 2.0 ORM models matching ERD §4.4, RLS scoping, and audit hash chain."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class UserModel(Base):
    """Platform staff account (zero patient PHI/PII)."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(32))
    facility_id: Mapped[UUID | None] = mapped_column(ForeignKey("facilities.id"), nullable=True)
    region: Mapped[str] = mapped_column(String(64))
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delegated_to_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    webauthn_public_key_pem: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RefreshTokenModel(Base):
    """Rotating refresh token family tracking for reuse revocation."""

    __tablename__ = "refresh_tokens"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    family_id: Mapped[UUID] = mapped_column(index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StepUpChallengeModel(Base):
    """Single-use proposal-bound step-up challenges (in-app code / WebAuthn)."""

    __tablename__ = "step_up_challenges"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    proposal_id: Mapped[UUID] = mapped_column(index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    challenge_digest: Mapped[str] = mapped_column(String(64))
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RateLimitBucketModel(Base):
    """DB-backed token bucket rate limiter (stateless across Vercel invocations)."""

    __tablename__ = "rate_limit_buckets"

    bucket_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    tokens: Mapped[float] = mapped_column(Float)
    last_refill_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AppStateModel(Base):
    """Global simulation/fixture state pointer."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(256))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class FacilityModel(Base):
    """Public health facility master record."""

    __tablename__ = "facilities"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    tier: Mapped[str] = mapped_column(String(16))
    region: Mapped[str] = mapped_column(String(64), index=True)
    has_cold_chain: Mapped[bool] = mapped_column(Boolean, default=True)
    is_cold_chain_verified: Mapped[bool] = mapped_column(Boolean, default=True)
    is_controlled_licensed: Mapped[bool] = mapped_column(Boolean, default=True)
    catchment_pop: Mapped[int] = mapped_column(Integer)
    procurement_budget_remaining: Mapped[float] = mapped_column(Float, default=50000.0)
    transport_budget_remaining: Mapped[float] = mapped_column(Float, default=15000.0)
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class MedicineModel(Base):
    """Canonical medicine master record."""

    __tablename__ = "medicines"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sku: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    inn_group: Mapped[str] = mapped_column(String(120))
    synonyms_json: Mapped[str] = mapped_column(Text, default="[]")
    base_unit: Mapped[str] = mapped_column(String(32))
    units_per_pack: Mapped[int] = mapped_column(Integer, default=1)
    pack_label: Mapped[str] = mapped_column(String(32), default="units")
    ven_class: Mapped[str] = mapped_column(String(4))
    aware_class: Mapped[str] = mapped_column(String(32))
    requires_cold_chain: Mapped[bool] = mapped_column(Boolean, default=False)
    is_controlled: Mapped[bool] = mapped_column(Boolean, default=False)
    min_shelf_life_days: Mapped[int] = mapped_column(Integer, default=30)
    unit_cost: Mapped[float] = mapped_column(Float)
    moq_base_units: Mapped[int] = mapped_column(Integer, default=10)
    max_transfer_units_per_dispatch: Mapped[int | None] = mapped_column(Integer, nullable=True)


class FacilityLaneModel(Base):
    """Direct transport lane between two facilities."""

    __tablename__ = "facility_lanes"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    from_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    to_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    distance_km: Mapped[float] = mapped_column(Float)
    transit_days: Mapped[int] = mapped_column(Integer)
    fixed_cost: Mapped[float] = mapped_column(Float)
    cost_per_unit: Mapped[float] = mapped_column(Float)
    max_units_per_dispatch: Mapped[int] = mapped_column(Integer)
    cold_chain_capable: Mapped[bool] = mapped_column(Boolean, default=True)


class RelayCorridorModel(Base):
    """Precomputed 2-hop relay corridor for Vital medicines."""

    __tablename__ = "relay_corridors"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    donor_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    hub_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    dest_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    total_distance_km: Mapped[float] = mapped_column(Float)
    total_transit_days: Mapped[int] = mapped_column(Integer)
    fixed_cost: Mapped[float] = mapped_column(Float)
    cost_per_unit: Mapped[float] = mapped_column(Float)
    max_units_per_dispatch: Mapped[int] = mapped_column(Integer)
    cold_chain_capable: Mapped[bool] = mapped_column(Boolean, default=True)


class InventoryBatchModel(Base):
    """Lot-level batch balance."""

    __tablename__ = "inventory_batches"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"), index=True)
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"), index=True)
    batch_number: Mapped[str] = mapped_column(String(64))
    on_hand_base: Mapped[int] = mapped_column(Integer)
    reserved_base: Mapped[int] = mapped_column(Integer, default=0)
    expiry_date: Mapped[date] = mapped_column(Date)
    is_quarantined: Mapped[bool] = mapped_column(Boolean, default=False)


class StockPositionModel(Base):
    """Derived facility-medicine stock balance and monotonic version."""

    __tablename__ = "stock_positions"

    facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"), primary_key=True)
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"), primary_key=True)
    stock_version: Mapped[int] = mapped_column(Integer, default=1)
    on_hand_base: Mapped[int] = mapped_column(Integer, default=0)
    reserved_base: Mapped[int] = mapped_column(Integer, default=0)
    in_transit_base: Mapped[int] = mapped_column(Integer, default=0)
    quarantined_base: Mapped[int] = mapped_column(Integer, default=0)
    daily_demand: Mapped[float] = mapped_column(Float, default=1.0)
    safety_stock: Mapped[int] = mapped_column(Integer, default=5)
    confidence: Mapped[float] = mapped_column(Float, default=0.95)
    outbound_frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    has_negative_collision: Mapped[bool] = mapped_column(Boolean, default=False)
    is_dirty: Mapped[bool] = mapped_column(Boolean, default=True)
    last_count_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InventoryLedgerModel(Base):
    """Append-only inventory movement ledger."""

    __tablename__ = "inventory_ledger"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"), index=True)
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"), index=True)
    batch_id: Mapped[UUID | None] = mapped_column(ForeignKey("inventory_batches.id"), nullable=True)
    movement_type: Mapped[str] = mapped_column(String(32))
    quantity_delta_base: Mapped[int] = mapped_column(Integer)
    is_negative_collision: Mapped[bool] = mapped_column(Boolean, default=False)
    reference_id: Mapped[str] = mapped_column(String(120))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    client_occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    server_recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class TransferProposalModel(Base):
    """10-state transfer proposal record."""

    __tablename__ = "transfer_proposals"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    fixture_id: Mapped[str] = mapped_column(String(64), index=True)
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"))
    from_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    via_relay_facility_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("facilities.id"), nullable=True
    )
    relay_corridor_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("relay_corridors.id"), nullable=True
    )
    to_facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("inventory_batches.id"))
    quantity_base: Mapped[int] = mapped_column(Integer)
    received_qty_base: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), index=True)
    source_stock_version: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(64))
    ven_class: Mapped[str] = mapped_column(String(4))
    proposed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    break_glass_cosigner_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    break_glass_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_break_glass: Mapped[bool] = mapped_column(Boolean, default=False)
    delegated_to: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProcurementProposalModel(Base):
    """Transfer-before-buy procurement proposal record."""

    __tablename__ = "procurement_proposals"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    fixture_id: Mapped[str] = mapped_column(String(64), index=True)
    facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"))
    recommended_qty_base: Mapped[int] = mapped_column(Integer)
    inbound_transfer_offset: Mapped[int] = mapped_column(Integer, default=0)
    total_cost: Mapped[float] = mapped_column(Float)
    savings_inr: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(32))
    source_stock_version: Mapped[int] = mapped_column(Integer)
    proposed_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")


class MaterializedRiskSummaryModel(Base):
    """Precomputed materialized read model for keyset-paginated dashboard & stockouts."""

    __tablename__ = "materialized_risk_summaries"
    __table_args__ = (
        UniqueConstraint("fixture_id", "facility_id", "medicine_id", name="uq_risk_summary_key"),
        Index("ix_risk_keyset", "fixture_id", "risk_score", "facility_id", "medicine_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    fixture_id: Mapped[str] = mapped_column(String(64), index=True)
    facility_id: Mapped[UUID] = mapped_column(ForeignKey("facilities.id"))
    medicine_id: Mapped[UUID] = mapped_column(ForeignKey("medicines.id"))
    facility_code: Mapped[str] = mapped_column(String(32))
    facility_name: Mapped[str] = mapped_column(String(120))
    medicine_sku: Mapped[str] = mapped_column(String(64))
    medicine_name: Mapped[str] = mapped_column(String(160))
    ven_class: Mapped[str] = mapped_column(String(4))
    on_hand_base: Mapped[int] = mapped_column(Integer)
    daily_demand_p50: Mapped[float] = mapped_column(Float)
    dos_p10: Mapped[float] = mapped_column(Float)
    dos_p50: Mapped[float] = mapped_column(Float)
    dos_p90: Mapped[float] = mapped_column(Float)
    stockout_probability: Mapped[float] = mapped_column(Float)
    risk_level: Mapped[str] = mapped_column(String(16))
    risk_score: Mapped[float] = mapped_column(Float)
    projected_wastage_units: Mapped[float] = mapped_column(Float, default=0.0)
    projected_wastage_inr: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.95)
    outbound_frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuditLogModel(Base):
    """Append-only hash-chained audit trail (UPDATE/DELETE revoked in PG, aborted in SQLite)."""

    __tablename__ = "audit_logs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sequence_num: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    actor_id: Mapped[UUID | None] = mapped_column(nullable=True)
    actor_role: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16), default="INFO")
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[UUID] = mapped_column()
    payload_json: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuditCheckpointModel(Base):
    """Ed25519 signed checkpoints over audit_logs."""

    __tablename__ = "audit_checkpoints"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    sequence_num: Mapped[int] = mapped_column(Integer, index=True)
    entry_hash: Mapped[str] = mapped_column(String(64))
    signature_b64: Mapped[str] = mapped_column(String(256))
    public_key_b64: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IdempotencyRecordModel(Base):
    """Idempotency-Key deduplication cache."""

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(128))
    status_code: Mapped[int] = mapped_column(Integer)
    response_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
