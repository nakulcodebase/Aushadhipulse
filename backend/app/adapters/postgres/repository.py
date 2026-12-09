"""SQLAlchemy repository implementing SupplyRepositoryPort for PostgreSQL 16 & unit-test SQLite."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.adapters.postgres.models import (
    AppStateModel,
    AuditCheckpointModel,
    AuditLogModel,
    FacilityLaneModel,
    FacilityModel,
    IdempotencyRecordModel,
    InventoryBatchModel,
    InventoryLedgerModel,
    MaterializedRiskSummaryModel,
    MedicineModel,
    ProcurementProposalModel,
    RateLimitBucketModel,
    RefreshTokenModel,
    RelayCorridorModel,
    StepUpChallengeModel,
    StockPositionModel,
    TransferProposalModel,
    UserModel,
)
from app.adapters.postgres.session import acquire_audit_lock, set_rls_session_context
from app.application.audit import (
    GENESIS_HASH,
    AuditCheckpointView,
    AuditRecordView,
    canonicalize_payload,
    compute_entry_hash,
    compute_payload_hash,
    sign_checkpoint,
)
from app.application.ports import (
    RiskSummaryRow,
    StoredProcurementProposal,
    StoredRefreshToken,
    StoredStepUpChallenge,
    StoredUser,
)
from app.application.security import hash_password
from app.domain.governance import (
    ActorContext,
    ProcurementStatus,
    Role,
    TransferProposal,
    TransferStatus,
)
from app.domain.ledger import InventoryBatch, LedgerEvent, StockPosition
from app.domain.master_data import AwareClass, Facility, FacilityTier, Medicine, VenClass
from app.domain.optimizer import RelayCorridor, TransportLane, VehicleRouteSpec
from app.fixtures.loader import load_golden_fixture


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class SqlAlchemySupplyRepository:
    """Concrete SQLAlchemy 2.0 repository adapter."""

    def __init__(self, session: Session) -> None:
        self._s = session

    def set_rls_context(self, actor: ActorContext | None) -> None:
        if actor is None:
            set_rls_session_context(self._s, facility_id=None, is_regional=False)
            return
        is_reg = actor.role in {Role.REGIONAL_APPROVER, Role.AUDITOR, Role.ADMIN}
        set_rls_session_context(self._s, facility_id=actor.facility_id, is_regional=is_reg)

    def commit(self) -> None:
        self._s.commit()

    def get_active_fixture_id(self) -> str:
        row = self._s.get(AppStateModel, "active_fixture_id")
        return row.value if row is not None else "operational_multibatch"

    def set_active_fixture_id(self, fixture_id: str, now: datetime) -> None:
        row = self._s.get(AppStateModel, "active_fixture_id")
        if row is None:
            self._s.add(AppStateModel(key="active_fixture_id", value=fixture_id, updated_at=now))
        else:
            row.value = fixture_id
            row.updated_at = now

    def _to_stored_user(self, row: UserModel) -> StoredUser:
        return StoredUser(
            id=row.id,
            username=row.username,
            display_name=row.display_name,
            password_hash=row.password_hash,
            role=Role(row.role),
            facility_id=row.facility_id,
            region=row.region,
            failed_login_attempts=row.failed_login_attempts,
            locked_until=_as_utc(row.locked_until),
            delegated_to_id=row.delegated_to_id,
            webauthn_public_key_pem=row.webauthn_public_key_pem,
            is_active=row.is_active,
        )

    def get_user_by_username(self, username: str) -> StoredUser | None:
        row = self._s.scalar(select(UserModel).where(UserModel.username == username))
        return self._to_stored_user(row) if row is not None else None

    def get_user_by_id(self, user_id: UUID) -> StoredUser | None:
        row = self._s.get(UserModel, user_id)
        return self._to_stored_user(row) if row is not None else None

    def get_delegated_from_user_id(self, delegate_user_id: UUID) -> UUID | None:
        row = self._s.scalar(select(UserModel).where(UserModel.delegated_to_id == delegate_user_id))
        return row.id if row is not None else None

    def update_user_login_state(
        self, user_id: UUID, failed_attempts: int, locked_until: datetime | None
    ) -> None:
        row = self._s.get(UserModel, user_id)
        if row is not None:
            row.failed_login_attempts = failed_attempts
            row.locked_until = locked_until

    def set_user_delegation(self, user_id: UUID, delegated_to_id: UUID | None) -> None:
        row = self._s.get(UserModel, user_id)
        if row is not None:
            row.delegated_to_id = delegated_to_id

    def save_refresh_token(self, token: StoredRefreshToken) -> None:
        self._s.add(
            RefreshTokenModel(
                id=token.id,
                family_id=token.family_id,
                user_id=token.user_id,
                token_hash=token.token_hash,
                expires_at=token.expires_at,
                rotated_at=token.rotated_at,
                revoked_at=token.revoked_at,
            )
        )

    def get_refresh_token_by_hash(self, token_hash: str) -> StoredRefreshToken | None:
        row = self._s.scalar(
            select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash)
        )
        if row is None:
            return None
        return StoredRefreshToken(
            id=row.id,
            family_id=row.family_id,
            user_id=row.user_id,
            token_hash=row.token_hash,
            expires_at=_as_utc(row.expires_at) or datetime.now(UTC),
            rotated_at=_as_utc(row.rotated_at),
            revoked_at=_as_utc(row.revoked_at),
        )

    def mark_refresh_token_rotated(self, token_id: UUID, now: datetime) -> None:
        row = self._s.get(RefreshTokenModel, token_id)
        if row is not None:
            row.rotated_at = now

    def revoke_refresh_family(self, family_id: UUID, now: datetime) -> None:
        rows = self._s.scalars(
            select(RefreshTokenModel).where(RefreshTokenModel.family_id == family_id)
        ).all()
        for r in rows:
            r.revoked_at = now

    def save_step_up_challenge(self, ch: StoredStepUpChallenge) -> None:
        self._s.add(
            StepUpChallengeModel(
                id=ch.id,
                proposal_id=ch.proposal_id,
                actor_id=ch.actor_id,
                challenge_digest=ch.challenge_digest,
                code_hash=ch.code_hash,
                expires_at=ch.expires_at,
                consumed_at=ch.consumed_at,
            )
        )

    def get_latest_step_up_challenge(
        self, proposal_id: UUID, actor_id: UUID
    ) -> StoredStepUpChallenge | None:
        row = self._s.scalar(
            select(StepUpChallengeModel)
            .where(
                StepUpChallengeModel.proposal_id == proposal_id,
                StepUpChallengeModel.actor_id == actor_id,
            )
            .order_by(StepUpChallengeModel.expires_at.desc())
        )
        if row is None:
            return None
        return StoredStepUpChallenge(
            id=row.id,
            proposal_id=row.proposal_id,
            actor_id=row.actor_id,
            challenge_digest=row.challenge_digest,
            code_hash=row.code_hash,
            expires_at=_as_utc(row.expires_at) or datetime.now(UTC),
            consumed_at=_as_utc(row.consumed_at),
        )

    def consume_step_up_challenge(self, challenge_id: UUID, now: datetime) -> None:
        row = self._s.get(StepUpChallengeModel, challenge_id)
        if row is not None:
            row.consumed_at = now

    def consume_rate_limit_token(
        self, bucket_key: str, capacity: int, refill_per_sec: float, now: datetime
    ) -> bool:
        row = self._s.get(RateLimitBucketModel, bucket_key)
        if row is None:
            self._s.add(
                RateLimitBucketModel(
                    bucket_key=bucket_key,
                    tokens=float(capacity - 1),
                    last_refill_at=now,
                )
            )
            return True
        last = _as_utc(row.last_refill_at) or now
        elapsed = max(0.0, (now - last).total_seconds())
        tokens = min(float(capacity), row.tokens + elapsed * refill_per_sec)
        if tokens < 1.0:
            row.tokens = tokens
            row.last_refill_at = now
            return False
        row.tokens = tokens - 1.0
        row.last_refill_at = now
        return True

    def get_idempotency_response(self, key: str, endpoint: str) -> tuple[int, str] | None:
        row = self._s.get(IdempotencyRecordModel, key)
        if row is None or row.endpoint != endpoint:
            return None
        return row.status_code, row.response_json

    def save_idempotency_response(
        self, key: str, endpoint: str, status_code: int, response_json: str, now: datetime
    ) -> None:
        if self._s.get(IdempotencyRecordModel, key) is None:
            self._s.add(
                IdempotencyRecordModel(
                    key=key,
                    endpoint=endpoint,
                    status_code=status_code,
                    response_json=response_json,
                    created_at=now,
                )
            )

    def list_facilities(self) -> tuple[Facility, ...]:
        rows = self._s.scalars(
            select(FacilityModel)
            .where(~FacilityModel.code.startswith("ARCHIVE-"))
            .order_by(FacilityModel.code)
        ).all()
        return tuple(
            Facility(
                id=r.id,
                code=r.code,
                name=r.name,
                tier=FacilityTier(r.tier),
                region=r.region,
                has_cold_chain=r.has_cold_chain,
                is_cold_chain_verified=r.is_cold_chain_verified,
                is_controlled_licensed=r.is_controlled_licensed,
                catchment_pop=r.catchment_pop,
                procurement_budget_remaining=r.procurement_budget_remaining,
                transport_budget_remaining=r.transport_budget_remaining,
                last_verified_at=_as_utc(r.last_verified_at),
            )
            for r in rows
        )

    def get_facility(self, facility_id: UUID) -> Facility | None:
        r = self._s.get(FacilityModel, facility_id)
        if r is None:
            return None
        return Facility(
            id=r.id,
            code=r.code,
            name=r.name,
            tier=FacilityTier(r.tier),
            region=r.region,
            has_cold_chain=r.has_cold_chain,
            is_cold_chain_verified=r.is_cold_chain_verified,
            is_controlled_licensed=r.is_controlled_licensed,
            catchment_pop=r.catchment_pop,
            procurement_budget_remaining=r.procurement_budget_remaining,
            transport_budget_remaining=r.transport_budget_remaining,
            last_verified_at=_as_utc(r.last_verified_at),
        )

    def list_medicines(self) -> tuple[Medicine, ...]:
        rows = self._s.scalars(
            select(MedicineModel)
            .where(~MedicineModel.sku.startswith("ARCHIVE-"))
            .order_by(MedicineModel.sku)
        ).all()
        return tuple(self._to_med(r) for r in rows)

    def get_medicine(self, medicine_id: UUID) -> Medicine | None:
        r = self._s.get(MedicineModel, medicine_id)
        return self._to_med(r) if r is not None else None

    def _to_med(self, r: MedicineModel) -> Medicine:
        return Medicine(
            id=r.id,
            sku=r.sku,
            name=r.name,
            inn_group=r.inn_group,
            synonyms=tuple(json.loads(r.synonyms_json)),
            base_unit=r.base_unit,
            units_per_pack=r.units_per_pack,
            pack_label=r.pack_label,
            ven_class=VenClass(r.ven_class),
            aware_class=AwareClass(r.aware_class),
            requires_cold_chain=r.requires_cold_chain,
            is_controlled=r.is_controlled,
            min_shelf_life_days=r.min_shelf_life_days,
            unit_cost=r.unit_cost,
            moq_base_units=r.moq_base_units,
            max_transfer_units_per_dispatch=r.max_transfer_units_per_dispatch,
        )

    def list_lanes(self) -> tuple[TransportLane, ...]:
        rows = self._s.scalars(select(FacilityLaneModel)).all()
        return tuple(
            TransportLane(
                id=r.id,
                from_facility_id=r.from_facility_id,
                to_facility_id=r.to_facility_id,
                distance_km=r.distance_km,
                transit_days=r.transit_days,
                fixed_cost=r.fixed_cost,
                cost_per_unit=r.cost_per_unit,
                max_units_per_dispatch=r.max_units_per_dispatch,
                cold_chain_capable=r.cold_chain_capable,
            )
            for r in rows
        )

    def list_relay_corridors(self) -> tuple[RelayCorridor, ...]:
        rows = self._s.scalars(select(RelayCorridorModel)).all()
        return tuple(
            RelayCorridor(
                id=r.id,
                donor_facility_id=r.donor_facility_id,
                hub_facility_id=r.hub_facility_id,
                dest_facility_id=r.dest_facility_id,
                total_distance_km=r.total_distance_km,
                total_transit_days=r.total_transit_days,
                fixed_cost=r.fixed_cost,
                cost_per_unit=r.cost_per_unit,
                max_units_per_dispatch=r.max_units_per_dispatch,
                cold_chain_capable=r.cold_chain_capable,
            )
            for r in rows
        )

    def list_routes(self) -> tuple[VehicleRouteSpec, ...]:
        lanes = self.list_lanes()
        return tuple(
            VehicleRouteSpec(
                id=ln.id,
                from_facility_id=ln.from_facility_id,
                to_facility_id=ln.to_facility_id,
                max_weight_kg=500.0,
                max_volume_m3=5.0,
                cold_box_slots=10,
            )
            for ln in lanes
        )

    def get_stock_position(self, facility_id: UUID, medicine_id: UUID) -> StockPosition | None:
        r = self._s.get(StockPositionModel, (facility_id, medicine_id))
        if r is None:
            return None
        return StockPosition(
            facility_id=r.facility_id,
            medicine_id=r.medicine_id,
            stock_version=r.stock_version,
            on_hand_base=r.on_hand_base,
            reserved_base=r.reserved_base,
            in_transit_base=r.in_transit_base,
            quarantined_base=r.quarantined_base,
            last_count_at=_as_utc(r.last_count_at),
            outbound_frozen=r.outbound_frozen,
            has_negative_collision=r.has_negative_collision,
        )

    def get_position_meta(
        self, facility_id: UUID, medicine_id: UUID
    ) -> tuple[float, int, float, bool]:
        r = self._s.get(StockPositionModel, (facility_id, medicine_id))
        if r is None:
            return 1.0, 5, 0.95, False
        return r.daily_demand, r.safety_stock, r.confidence, r.is_dirty

    def save_stock_position(
        self,
        pos: StockPosition,
        daily_demand: float,
        safety_stock: int,
        confidence: float,
        is_dirty: bool,
    ) -> None:
        r = self._s.get(StockPositionModel, (pos.facility_id, pos.medicine_id))
        if r is None:
            self._s.add(
                StockPositionModel(
                    facility_id=pos.facility_id,
                    medicine_id=pos.medicine_id,
                    stock_version=pos.stock_version,
                    on_hand_base=pos.on_hand_base,
                    reserved_base=pos.reserved_base,
                    in_transit_base=pos.in_transit_base,
                    quarantined_base=pos.quarantined_base,
                    daily_demand=daily_demand,
                    safety_stock=safety_stock,
                    confidence=confidence,
                    outbound_frozen=pos.outbound_frozen,
                    has_negative_collision=pos.has_negative_collision,
                    is_dirty=is_dirty,
                    last_count_at=pos.last_count_at,
                )
            )
        else:
            r.stock_version = pos.stock_version
            r.on_hand_base = pos.on_hand_base
            r.reserved_base = pos.reserved_base
            r.in_transit_base = pos.in_transit_base
            r.quarantined_base = pos.quarantined_base
            r.daily_demand = daily_demand
            r.safety_stock = safety_stock
            r.confidence = confidence
            r.outbound_frozen = pos.outbound_frozen
            r.has_negative_collision = pos.has_negative_collision
            r.is_dirty = is_dirty
            r.last_count_at = pos.last_count_at

    def list_batches(self, facility_id: UUID, medicine_id: UUID) -> tuple[InventoryBatch, ...]:
        rows = self._s.scalars(
            select(InventoryBatchModel)
            .where(
                InventoryBatchModel.facility_id == facility_id,
                InventoryBatchModel.medicine_id == medicine_id,
            )
            .order_by(InventoryBatchModel.expiry_date)
        ).all()
        return tuple(
            InventoryBatch(
                id=r.id,
                facility_id=r.facility_id,
                medicine_id=r.medicine_id,
                batch_number=r.batch_number,
                on_hand_base=r.on_hand_base,
                reserved_base=r.reserved_base,
                expiry_date=r.expiry_date,
                is_quarantined=r.is_quarantined,
            )
            for r in rows
        )

    def get_batch(self, batch_id: UUID) -> InventoryBatch | None:
        r = self._s.get(InventoryBatchModel, batch_id)
        if r is None:
            return None
        return InventoryBatch(
            id=r.id,
            facility_id=r.facility_id,
            medicine_id=r.medicine_id,
            batch_number=r.batch_number,
            on_hand_base=r.on_hand_base,
            reserved_base=r.reserved_base,
            expiry_date=r.expiry_date,
            is_quarantined=r.is_quarantined,
        )

    def save_batch(self, batch: InventoryBatch) -> None:
        r = self._s.get(InventoryBatchModel, batch.id)
        if r is None:
            self._s.add(
                InventoryBatchModel(
                    id=batch.id,
                    facility_id=batch.facility_id,
                    medicine_id=batch.medicine_id,
                    batch_number=batch.batch_number,
                    on_hand_base=batch.on_hand_base,
                    reserved_base=batch.reserved_base,
                    expiry_date=batch.expiry_date,
                    is_quarantined=batch.is_quarantined,
                )
            )
        else:
            r.on_hand_base = batch.on_hand_base
            r.reserved_base = batch.reserved_base
            r.is_quarantined = batch.is_quarantined

    def append_ledger_event(self, event: LedgerEvent) -> None:
        self._s.add(
            InventoryLedgerModel(
                id=event.id,
                facility_id=event.facility_id,
                medicine_id=event.medicine_id,
                batch_id=event.batch_id,
                movement_type=event.movement_type.value,
                quantity_delta_base=event.quantity_delta_base,
                is_negative_collision=event.is_negative_collision,
                reference_id=event.reference_id,
                idempotency_key=event.idempotency_key,
                client_occurred_at=event.client_occurred_at,
                server_recorded_at=event.server_recorded_at,
            )
        )

    def list_risk_summaries(
        self,
        fixture_id: str,
        facility_id_filter: UUID | None,
        cursor_score: float | None,
        cursor_fac: UUID | None,
        cursor_med: UUID | None,
        limit: int,
    ) -> tuple[RiskSummaryRow, ...]:
        stmt = select(MaterializedRiskSummaryModel).where(
            MaterializedRiskSummaryModel.fixture_id == fixture_id
        )
        if facility_id_filter is not None:
            stmt = stmt.where(MaterializedRiskSummaryModel.facility_id == facility_id_filter)
        if cursor_score is not None and cursor_fac is not None and cursor_med is not None:
            stmt = stmt.where(
                (MaterializedRiskSummaryModel.risk_score < cursor_score)
                | (
                    (MaterializedRiskSummaryModel.risk_score == cursor_score)
                    & (MaterializedRiskSummaryModel.facility_id > cursor_fac)
                )
            )
        stmt = stmt.order_by(
            MaterializedRiskSummaryModel.risk_score.desc(),
            MaterializedRiskSummaryModel.facility_id.asc(),
            MaterializedRiskSummaryModel.medicine_id.asc(),
        ).limit(limit)
        rows = self._s.scalars(stmt).all()
        return tuple(
            RiskSummaryRow(
                fixture_id=r.fixture_id,
                facility_id=r.facility_id,
                medicine_id=r.medicine_id,
                facility_code=r.facility_code,
                facility_name=r.facility_name,
                medicine_sku=r.medicine_sku,
                medicine_name=r.medicine_name,
                ven_class=r.ven_class,
                on_hand_base=r.on_hand_base,
                daily_demand_p50=r.daily_demand_p50,
                dos_p10=r.dos_p10,
                dos_p50=r.dos_p50,
                dos_p90=r.dos_p90,
                stockout_probability=r.stockout_probability,
                risk_level=r.risk_level,
                risk_score=r.risk_score,
                projected_wastage_units=r.projected_wastage_units,
                projected_wastage_inr=r.projected_wastage_inr,
                confidence=r.confidence,
                outbound_frozen=r.outbound_frozen,
                evidence_json=r.evidence_json,
            )
            for r in rows
        )

    def replace_risk_summaries(self, fixture_id: str, rows: tuple[RiskSummaryRow, ...]) -> None:
        self._s.execute(
            delete(MaterializedRiskSummaryModel).where(
                MaterializedRiskSummaryModel.fixture_id == fixture_id
            )
        )
        for row in rows:
            self._s.add(
                MaterializedRiskSummaryModel(
                    id=uuid4(),
                    fixture_id=row.fixture_id,
                    facility_id=row.facility_id,
                    medicine_id=row.medicine_id,
                    facility_code=row.facility_code,
                    facility_name=row.facility_name,
                    medicine_sku=row.medicine_sku,
                    medicine_name=row.medicine_name,
                    ven_class=row.ven_class,
                    on_hand_base=row.on_hand_base,
                    daily_demand_p50=row.daily_demand_p50,
                    dos_p10=row.dos_p10,
                    dos_p50=row.dos_p50,
                    dos_p90=row.dos_p90,
                    stockout_probability=row.stockout_probability,
                    risk_level=row.risk_level,
                    risk_score=row.risk_score,
                    projected_wastage_units=row.projected_wastage_units,
                    projected_wastage_inr=row.projected_wastage_inr,
                    confidence=row.confidence,
                    outbound_frozen=row.outbound_frozen,
                    evidence_json=row.evidence_json,
                )
            )

    def _to_transfer(self, r: TransferProposalModel) -> tuple[TransferProposal, str]:
        return (
            TransferProposal(
                id=r.id,
                fixture_id=r.fixture_id,
                medicine_id=r.medicine_id,
                from_facility_id=r.from_facility_id,
                via_relay_facility_id=r.via_relay_facility_id,
                relay_corridor_id=r.relay_corridor_id,
                to_facility_id=r.to_facility_id,
                batch_id=r.batch_id,
                quantity_base=r.quantity_base,
                received_qty_base=r.received_qty_base,
                status=TransferStatus(r.status),
                source_stock_version=r.source_stock_version,
                model_version=r.model_version,
                ven_class=VenClass(r.ven_class),
                proposed_by=r.proposed_by,
                approved_by=r.approved_by,
                break_glass_cosigner_id=r.break_glass_cosigner_id,
                break_glass_reason=r.break_glass_reason,
                is_break_glass=r.is_break_glass,
                delegated_to=r.delegated_to,
                expires_at=_as_utc(r.expires_at),
                escalated_at=_as_utc(r.escalated_at),
            ),
            r.evidence_json,
        )

    def list_transfers(self, fixture_id: str) -> tuple[tuple[TransferProposal, str], ...]:
        rows = self._s.scalars(
            select(TransferProposalModel)
            .where(TransferProposalModel.fixture_id == fixture_id)
            .order_by(TransferProposalModel.created_at.asc())
        ).all()
        return tuple(self._to_transfer(r) for r in rows)

    def get_transfer(self, transfer_id: UUID) -> tuple[TransferProposal, str] | None:
        r = self._s.get(TransferProposalModel, transfer_id)
        return self._to_transfer(r) if r is not None else None

    def save_transfer(
        self, proposal: TransferProposal, evidence_json: str, now: datetime
    ) -> None:
        r = self._s.get(TransferProposalModel, proposal.id)
        if r is None:
            self._s.add(
                TransferProposalModel(
                    id=proposal.id,
                    fixture_id=proposal.fixture_id,
                    medicine_id=proposal.medicine_id,
                    from_facility_id=proposal.from_facility_id,
                    via_relay_facility_id=proposal.via_relay_facility_id,
                    relay_corridor_id=proposal.relay_corridor_id,
                    to_facility_id=proposal.to_facility_id,
                    batch_id=proposal.batch_id,
                    quantity_base=proposal.quantity_base,
                    received_qty_base=proposal.received_qty_base,
                    status=proposal.status.value,
                    source_stock_version=proposal.source_stock_version,
                    model_version=proposal.model_version,
                    ven_class=proposal.ven_class.value,
                    proposed_by=proposal.proposed_by,
                    approved_by=proposal.approved_by,
                    break_glass_cosigner_id=proposal.break_glass_cosigner_id,
                    break_glass_reason=proposal.break_glass_reason,
                    is_break_glass=proposal.is_break_glass,
                    delegated_to=proposal.delegated_to,
                    expires_at=proposal.expires_at,
                    escalated_at=proposal.escalated_at,
                    evidence_json=evidence_json,
                    created_at=now,
                )
            )
        else:
            r.status = proposal.status.value
            r.received_qty_base = proposal.received_qty_base
            r.approved_by = proposal.approved_by
            r.break_glass_cosigner_id = proposal.break_glass_cosigner_id
            r.break_glass_reason = proposal.break_glass_reason
            r.is_break_glass = proposal.is_break_glass
            r.delegated_to = proposal.delegated_to
            r.expires_at = proposal.expires_at
            r.escalated_at = proposal.escalated_at
            r.evidence_json = evidence_json

    def list_procurement(self, fixture_id: str) -> tuple[StoredProcurementProposal, ...]:
        rows = self._s.scalars(
            select(ProcurementProposalModel).where(
                ProcurementProposalModel.fixture_id == fixture_id
            )
        ).all()
        return tuple(
            StoredProcurementProposal(
                id=r.id,
                fixture_id=r.fixture_id,
                facility_id=r.facility_id,
                medicine_id=r.medicine_id,
                recommended_qty_base=r.recommended_qty_base,
                inbound_transfer_offset=r.inbound_transfer_offset,
                total_cost=r.total_cost,
                savings_inr=r.savings_inr,
                status=ProcurementStatus(r.status),
                source_stock_version=r.source_stock_version,
                proposed_by=r.proposed_by,
                approved_by=r.approved_by,
                evidence_json=r.evidence_json,
            )
            for r in rows
        )

    def get_procurement(self, procurement_id: UUID) -> StoredProcurementProposal | None:
        r = self._s.get(ProcurementProposalModel, procurement_id)
        if r is None:
            return None
        return StoredProcurementProposal(
            id=r.id,
            fixture_id=r.fixture_id,
            facility_id=r.facility_id,
            medicine_id=r.medicine_id,
            recommended_qty_base=r.recommended_qty_base,
            inbound_transfer_offset=r.inbound_transfer_offset,
            total_cost=r.total_cost,
            savings_inr=r.savings_inr,
            status=ProcurementStatus(r.status),
            source_stock_version=r.source_stock_version,
            proposed_by=r.proposed_by,
            approved_by=r.approved_by,
            evidence_json=r.evidence_json,
        )

    def save_procurement(self, proc: StoredProcurementProposal) -> None:
        r = self._s.get(ProcurementProposalModel, proc.id)
        if r is None:
            self._s.add(
                ProcurementProposalModel(
                    id=proc.id,
                    fixture_id=proc.fixture_id,
                    facility_id=proc.facility_id,
                    medicine_id=proc.medicine_id,
                    recommended_qty_base=proc.recommended_qty_base,
                    inbound_transfer_offset=proc.inbound_transfer_offset,
                    total_cost=proc.total_cost,
                    savings_inr=proc.savings_inr,
                    status=proc.status.value,
                    source_stock_version=proc.source_stock_version,
                    proposed_by=proc.proposed_by,
                    approved_by=proc.approved_by,
                    evidence_json=proc.evidence_json,
                )
            )
        else:
            r.status = proc.status.value
            r.approved_by = proc.approved_by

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
    ) -> AuditRecordView:
        acquire_audit_lock(self._s)
        last = self._s.scalar(
            select(AuditLogModel).order_by(AuditLogModel.sequence_num.desc()).limit(1)
        )
        seq = (last.sequence_num + 1) if last is not None else 1
        prev_hash = last.entry_hash if last is not None else GENESIS_HASH
        canon = canonicalize_payload(payload_dict)
        p_hash = compute_payload_hash(canon)
        e_hash = compute_entry_hash(
            prev_hash=prev_hash,
            sequence_num=seq,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            payload_hash=p_hash,
        )
        row = AuditLogModel(
            id=uuid4(),
            sequence_num=seq,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            severity=severity,
            entity_type=entity_type,
            entity_id=entity_id,
            payload_json=canon,
            payload_hash=p_hash,
            prev_hash=prev_hash,
            entry_hash=e_hash,
            created_at=now,
        )
        self._s.add(row)
        self._s.flush()

        # Emit signed Ed25519 checkpoint
        sig_b64, pub_b64 = sign_checkpoint(seq, e_hash, ed25519_seed_b64)
        self._s.add(
            AuditCheckpointModel(
                id=uuid4(),
                sequence_num=seq,
                entry_hash=e_hash,
                signature_b64=sig_b64,
                public_key_b64=pub_b64,
                created_at=now,
            )
        )
        return AuditRecordView(
            sequence_num=seq,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            payload_json=canon,
            payload_hash=p_hash,
            prev_hash=prev_hash,
            entry_hash=e_hash,
            created_at=now,
        )

    def list_audit_entries(self) -> tuple[AuditRecordView, ...]:
        rows = self._s.scalars(
            select(AuditLogModel).order_by(AuditLogModel.sequence_num.asc())
        ).all()
        return tuple(
            AuditRecordView(
                sequence_num=r.sequence_num,
                actor_id=r.actor_id,
                actor_role=r.actor_role,
                action=r.action,
                entity_type=r.entity_type,
                entity_id=r.entity_id,
                payload_json=r.payload_json,
                payload_hash=r.payload_hash,
                prev_hash=r.prev_hash,
                entry_hash=r.entry_hash,
                created_at=_as_utc(r.created_at) or datetime.now(UTC),
            )
            for r in rows
        )

    def get_latest_audit_checkpoint(self) -> AuditCheckpointView | None:
        row = self._s.scalar(
            select(AuditCheckpointModel).order_by(AuditCheckpointModel.sequence_num.desc()).limit(1)
        )
        if row is None:
            return None
        return AuditCheckpointView(
            sequence_num=row.sequence_num,
            entry_hash=row.entry_hash,
            signature_b64=row.signature_b64,
            public_key_b64=row.public_key_b64,
        )

    def load_fixture_into_db(
        self, fixture_id: str, proposer_id: UUID, now: datetime
    ) -> None:
        """Reset operational tables to the chosen simulated golden fixture (dev/demo only)."""
        fx = load_golden_fixture(fixture_id)
        for tbl in (
            ProcurementProposalModel,
            TransferProposalModel,
            MaterializedRiskSummaryModel,
            StockPositionModel,
            RelayCorridorModel,
            FacilityLaneModel,
        ):
            self._s.execute(delete(tbl))

        if self._s.bind is not None and self._s.bind.dialect.name == "postgresql":
            self._s.execute(text("TRUNCATE inventory_ledger CASCADE;"))
            self._s.execute(delete(InventoryBatchModel))
            self._s.execute(delete(MedicineModel))
        else:
            for b in self._s.scalars(select(InventoryBatchModel)).all():
                ref = self._s.scalar(
                    select(InventoryLedgerModel.id)
                    .where(InventoryLedgerModel.batch_id == b.id)
                    .limit(1)
                )
                if ref is None:
                    self._s.delete(b)
                else:
                    b.on_hand_base = 0
                    b.reserved_base = 0
            for m in self._s.scalars(select(MedicineModel)).all():
                ref = self._s.scalar(
                    select(InventoryLedgerModel.id)
                    .where(InventoryLedgerModel.medicine_id == m.id)
                    .limit(1)
                )
                if ref is None:
                    self._s.delete(m)
                else:
                    m.sku = f"ARCHIVE-{m.sku}-{str(m.id)[:6]}"
            self._s.flush()

        # Clear user facility references before swapping fixture facility UUIDs
        for u in self._s.scalars(select(UserModel)).all():
            u.facility_id = None
        self._s.flush()

        for fac in fx.facilities:
            by_code = self._s.scalar(select(FacilityModel).where(FacilityModel.code == fac.code))
            if by_code is not None and by_code.id != fac.id:
                # Re-point any historical ledger events in dev/test before replacing facility row
                if self._s.bind is not None and self._s.bind.dialect.name == "postgresql":
                    self._s.execute(text("TRUNCATE inventory_ledger CASCADE;"))
                has_ledger = self._s.scalar(
                    select(InventoryLedgerModel.id).where(
                        InventoryLedgerModel.facility_id == by_code.id
                    ).limit(1)
                )
                if has_ledger is None:
                    self._s.delete(by_code)
                    self._s.flush()
                else:
                    by_code.code = f"ARCHIVE-{by_code.code}-{str(by_code.id)[:6]}"
                    self._s.flush()

            existing_fac = self._s.get(FacilityModel, fac.id)
            if existing_fac is None:
                self._s.add(
                    FacilityModel(
                        id=fac.id,
                        code=fac.code,
                        name=fac.name,
                        tier=fac.tier.value,
                        region=fac.region,
                        has_cold_chain=fac.has_cold_chain,
                        is_cold_chain_verified=fac.is_cold_chain_verified,
                        is_controlled_licensed=fac.is_controlled_licensed,
                        catchment_pop=fac.catchment_pop,
                        procurement_budget_remaining=fac.procurement_budget_remaining,
                        transport_budget_remaining=fac.transport_budget_remaining,
                        last_verified_at=fac.last_verified_at,
                    )
                )
            else:
                existing_fac.code = fac.code
                existing_fac.name = fac.name
                existing_fac.region = fac.region
                existing_fac.is_cold_chain_verified = fac.is_cold_chain_verified

        # Ensure demo users map cleanly to the active fixture's facility IDs & region
        region = fx.facilities[0].region
        fac_a_id = fx.facilities_by_code["FAC-A"].id
        fac_b_id = fx.facilities_by_code["FAC-B"].id
        fac_c_id = fx.facilities_by_code["FAC-C"].id
        demo_pw_hash = hash_password("DemoPass#2026")
        demo_users = [
            ("pharmacist_a", "Pharmacist Rampur (Demo)", Role.PHARMACIST, fac_a_id),
            ("pharmacist_b", "Pharmacist Shivpuri (Demo)", Role.PHARMACIST, fac_b_id),
            ("pharmacist_c", "Pharmacist Kolaras (Demo)", Role.PHARMACIST, fac_c_id),
            ("manager_a", "Manager FAC-A (Demo)", Role.FACILITY_MANAGER, fac_a_id),
            ("manager_b", "Manager FAC-B (Demo)", Role.FACILITY_MANAGER, fac_b_id),
            ("approver_reg", "Regional Approver (Demo)", Role.REGIONAL_APPROVER, None),
            ("auditor_1", "District Auditor (Demo)", Role.AUDITOR, None),
            ("admin_1", "Platform Admin (Demo)", Role.ADMIN, None),
        ]
        for uname, dname, urole, f_id in demo_users:
            existing_user = self._s.scalar(select(UserModel).where(UserModel.username == uname))
            if existing_user is None:
                self._s.add(
                    UserModel(
                        id=uuid4(),
                        username=uname,
                        display_name=dname,
                        password_hash=demo_pw_hash,
                        role=urole.value,
                        facility_id=f_id,
                        region=region,
                        is_active=True,
                    )
                )
            else:
                existing_user.facility_id = f_id
                existing_user.region = region

        self._s.flush()

        for med in fx.medicines:
            self._s.add(
                MedicineModel(
                    id=med.id,
                    sku=med.sku,
                    name=med.name,
                    inn_group=med.inn_group,
                    synonyms_json=json.dumps(list(med.synonyms)),
                    base_unit=med.base_unit,
                    units_per_pack=med.units_per_pack,
                    pack_label=med.pack_label,
                    ven_class=med.ven_class.value,
                    aware_class=med.aware_class.value,
                    requires_cold_chain=med.requires_cold_chain,
                    is_controlled=med.is_controlled,
                    min_shelf_life_days=med.min_shelf_life_days,
                    unit_cost=med.unit_cost,
                    moq_base_units=med.moq_base_units,
                    max_transfer_units_per_dispatch=med.max_transfer_units_per_dispatch,
                )
            )
        self._s.flush()
        for ln in fx.lanes:
            self._s.add(
                FacilityLaneModel(
                    id=ln.id,
                    from_facility_id=ln.from_facility_id,
                    to_facility_id=ln.to_facility_id,
                    distance_km=ln.distance_km,
                    transit_days=ln.transit_days,
                    fixed_cost=ln.fixed_cost,
                    cost_per_unit=ln.cost_per_unit,
                    max_units_per_dispatch=ln.max_units_per_dispatch,
                    cold_chain_capable=ln.cold_chain_capable,
                )
            )
        for rc in fx.relay_corridors:
            self._s.add(
                RelayCorridorModel(
                    id=rc.id,
                    donor_facility_id=rc.donor_facility_id,
                    hub_facility_id=rc.hub_facility_id,
                    dest_facility_id=rc.dest_facility_id,
                    total_distance_km=rc.total_distance_km,
                    total_transit_days=rc.total_transit_days,
                    fixed_cost=rc.fixed_cost,
                    cost_per_unit=rc.cost_per_unit,
                    max_units_per_dispatch=rc.max_units_per_dispatch,
                    cold_chain_capable=rc.cold_chain_capable,
                )
            )
        for st_list in fx.states_by_med.values():
            for st in st_list:
                self._s.add(
                    StockPositionModel(
                        facility_id=st.facility.id,
                        medicine_id=st.position.medicine_id,
                        stock_version=st.position.stock_version,
                        on_hand_base=st.position.on_hand_base,
                        reserved_base=st.position.reserved_base,
                        in_transit_base=st.position.in_transit_base,
                        quarantined_base=st.position.quarantined_base,
                        daily_demand=st.daily_demand,
                        safety_stock=st.safety_stock,
                        confidence=st.confidence,
                        outbound_frozen=st.position.outbound_frozen,
                        has_negative_collision=st.position.has_negative_collision,
                        is_dirty=True,
                        last_count_at=st.position.last_count_at,
                    )
                )
                for batch in st.batches:
                    self._s.add(
                        InventoryBatchModel(
                            id=batch.id,
                            facility_id=batch.facility_id,
                            medicine_id=batch.medicine_id,
                            batch_number=batch.batch_number,
                            on_hand_base=batch.on_hand_base,
                            reserved_base=batch.reserved_base,
                            expiry_date=batch.expiry_date,
                            is_quarantined=batch.is_quarantined,
                        )
                    )
        self._s.flush()
