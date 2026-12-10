"""Use-case application service orchestrating ledger, optimizer, TOCTOU, procurement & audit."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from app.application.audit import AuditCheckpointView, verify_audit_chain
from app.application.authz import Action, ResourceContext, authorize
from app.application.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitedError,
    UnprocessableError,
)
from app.application.evidence_mapper import (
    build_risk_summary_row,
    build_transfer_evidence,
    render_narrative_from_json,
)
from app.application.ports import (
    RiskSummaryRow,
    StoredProcurementProposal,
    StoredStepUpChallenge,
    SupplyRepositoryPort,
)
from app.application.security import (
    compute_proposal_challenge_digest,
    generate_single_use_approval_code,
    hash_token,
    verify_constant_time,
    verify_password,
    verify_webauthn_p256_assertion,
)
from app.domain.expiry import simulate_fefo_expiry
from app.domain.explanations import (
    ExplanationEvidence,
    render_deterministic_narrative,
    verify_llm_narrative,
)
from app.domain.governance import (
    ActorContext,
    GovernanceViolation,
    ProcurementStatus,
    Role,
    TransferProposal,
    TransferStatus,
    approve_break_glass,
    approve_transfer,
    check_segregation_of_duties,
    dispatch_transfer,
    donor_confirm_transfer,
    receive_transfer,
)
from app.domain.lead_time import LeadTimeStats
from app.domain.ledger import (
    InventoryBatch,
    LedgerEvent,
    MovementType,
    StockPosition,
    apply_ledger_event,
    release_batch_reservation,
    reserve_batch_stock,
)
from app.domain.master_data import AwareClass, Facility, Medicine, VenClass
from app.domain.optimizer import (
    CandidateTransfer,
    FacilityMedicineState,
    TwoStageOptimizationResult,
    run_two_stage_optimization,
)
from app.domain.ports.clock import Clock
from app.domain.ports.solver import SolverPort
from app.domain.procurement import ProcurementCandidate, plan_transfer_before_buy_knapsack
from app.domain.staleness import assess_staleness
from app.domain.what_if import WhatIfScenarioInput, run_what_if_simulation


class SupplyService:
    """Primary use-case service for AushadhiPulse supply intelligence and governance."""

    def __init__(
        self,
        repo: SupplyRepositoryPort,
        clock: Clock,
        solver: SolverPort,
        ed25519_seed_b64: str,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._solver = solver
        self._ed25519_seed = ed25519_seed_b64

    def _audit(
        self,
        actor: ActorContext,
        action: str,
        entity_type: str,
        entity_id: UUID,
        payload: dict[str, Any],
        now: datetime,
        severity: str = "INFO",
    ) -> None:
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action=action,
            severity=severity,
            entity_type=entity_type,
            entity_id=entity_id,
            payload_dict=payload,
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )

    def _require_transfer_and_auth(
        self,
        actor: ActorContext,
        transfer_id: UUID,
        action: Action,
        *,
        scope_recipient: bool = False,
    ) -> tuple[TransferProposal, str]:
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        fac_id = prop.to_facility_id if scope_recipient else prop.from_facility_id
        fac = self._repo.get_facility(fac_id)
        resource = ResourceContext(
            region=fac.region if fac else None,
            to_facility_id=prop.to_facility_id if scope_recipient else None,
            from_facility_id=None if scope_recipient else prop.from_facility_id,
        )
        authorize(actor, action, resource)
        return prop, ev_json

    def _require_source_inventory(
        self, prop: TransferProposal
    ) -> tuple[StockPosition, InventoryBatch, Medicine, float, int, float]:
        pos = self._repo.get_stock_position(prop.from_facility_id, prop.medicine_id)
        batch = self._repo.get_batch(prop.batch_id)
        med = self._repo.get_medicine(prop.medicine_id)
        if pos is None or batch is None or med is None:
            raise NotFoundError("INVENTORY_NOT_FOUND", "Source inventory missing.")
        daily_demand, safety_stock, confidence, _ = self._repo.get_position_meta(
            prop.from_facility_id, prop.medicine_id
        )
        return pos, batch, med, daily_demand, safety_stock, confidence

    def _collect_states_by_medicine(
        self,
        facilities: tuple[Facility, ...],
        medicines: tuple[Medicine, ...],
        today: date,
        *,
        include_fefo: bool,
    ) -> tuple[dict[UUID, tuple[FacilityMedicineState, ...]], list[RiskSummaryRow]]:
        fixture_id = self._repo.get_active_fixture_id()
        states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]] = {}
        summary_rows: list[RiskSummaryRow] = []

        for med in medicines:
            st_list: list[FacilityMedicineState] = []
            for fac in facilities:
                pos = self._repo.get_stock_position(fac.id, med.id)
                if pos is None:
                    continue
                d_dem, s_stock, conf, _ = self._repo.get_position_meta(fac.id, med.id)
                batches = self._repo.list_batches(fac.id, med.id)
                proj_map: dict[UUID, float] = {}
                if include_fefo:
                    fefo = simulate_fefo_expiry(
                        fac.id, med.id, batches, d_dem, today, med.horizon_days, med.unit_cost
                    )
                    proj_map = {
                        bp.batch_id: bp.projected_expired_base
                        for bp in fefo.batch_projections
                        if bp.projected_expired_base > 0.0
                    }
                    summary_rows.append(
                        build_risk_summary_row(
                            fixture_id=fixture_id,
                            facility=fac,
                            medicine=med,
                            pos=pos,
                            daily_demand=d_dem,
                            safety_stock=s_stock,
                            confidence=conf,
                            fefo=fefo,
                        )
                    )
                st_list.append(
                    FacilityMedicineState(
                        facility=fac,
                        position=pos,
                        batches=batches,
                        daily_demand=d_dem,
                        safety_stock=s_stock,
                        confidence=conf,
                        projected_expiry_by_batch=proj_map,
                    )
                )
            states_by_med[med.id] = tuple(st_list)
        return states_by_med, summary_rows

    def _resolve_proposer_id(self, facility: Facility | None, actor: ActorContext) -> UUID:
        if facility is not None and "-" in facility.code:
            mgr = self._repo.get_user_by_username(f"manager_{facility.code.split('-')[1].lower()}")
            if mgr is not None:
                return mgr.id
        fallback_mgr = self._repo.get_user_by_username("manager_a")
        if fallback_mgr is not None:
            return fallback_mgr.id
        actor_in_db = self._repo.get_user_by_id(actor.id)
        return actor_in_db.id if actor_in_db is not None else actor.id

    def switch_fixture(self, actor: ActorContext, fixture_id: str) -> dict[str, Any]:
        """Switch between Fixture A and Fixture B simulated scenarios."""
        authorize(actor, Action.SWITCH_FIXTURE, ResourceContext(region=actor.region))
        if fixture_id not in {"problem_statement_xyz", "operational_multibatch"}:
            raise UnprocessableError("UNKNOWN_FIXTURE", f"Unknown fixture_id: {fixture_id}")
        now = self._clock.now()
        self._repo.load_fixture_into_db(fixture_id)
        self._repo.set_active_fixture_id(fixture_id, now)
        result = self.recompute_intelligence(actor, force_full=True)
        self._audit(
            actor,
            "SWITCH_FIXTURE",
            "FIXTURE",
            UUID("00000000-0000-0000-0000-000000000001"),
            {"fixture_id": fixture_id},
            now,
        )
        self._repo.commit()
        return {"fixture_id": fixture_id, **result}

    def get_dashboard_summary(
        self,
        actor: ActorContext,
        *,
        cursor_score: float | None = None,
        cursor_fac: UUID | None = None,
        cursor_med: UUID | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Serve keyset-paginated materialized risk summary scoped by actor role/facility."""
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        fixture_id = self._repo.get_active_fixture_id()
        fac_filter = (
            actor.facility_id
            if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}
            else None
        )
        rows = self._repo.list_risk_summaries(
            fixture_id, fac_filter, cursor_score, cursor_fac, cursor_med, limit
        )
        transfers = self._repo.list_transfers(fixture_id)
        if fac_filter is not None:
            transfers = tuple(
                t
                for t in transfers
                if t[0].from_facility_id == fac_filter or t[0].to_facility_id == fac_filter
            )
        procurement = self._repo.list_procurement(fixture_id)
        if fac_filter is not None:
            procurement = tuple(p for p in procurement if p.facility_id == fac_filter)

        next_cursor = None
        if len(rows) == limit:
            last = rows[-1]
            next_cursor = {
                "score": last.risk_score,
                "facility_id": str(last.facility_id),
                "medicine_id": str(last.medicine_id),
            }
        return {
            "fixture_id": fixture_id,
            "kpis": {
                "critical_series_count": sum(1 for r in rows if r.risk_level == "CRITICAL"),
                "projected_wastage_inr": round(sum(r.projected_wastage_inr for r in rows), 2),
                "pending_transfers_count": sum(
                    1 for t, _ in transfers if t.status is TransferStatus.PENDING_APPROVAL
                ),
                "procurement_savings_inr": round(sum(p.savings_inr for p in procurement), 2),
            },
            "items": [asdict(r) for r in rows],
            "next_cursor": next_cursor,
        }

    def get_stockouts(self, actor: ActorContext, lang: str = "en") -> list[dict[str, Any]]:
        """Return probabilistic stockout intelligence and rendered ExplanationEvidence."""
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        fixture_id = self._repo.get_active_fixture_id()
        fac_filter = (
            actor.facility_id
            if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}
            else None
        )
        rows = self._repo.list_risk_summaries(fixture_id, fac_filter, None, None, None, 200)
        return [
            {
                **asdict(r),
                "evidence": json.loads(r.evidence_json) if r.evidence_json else {},
                "lang": lang,
            }
            for r in rows
        ]

    def get_expiries(self, actor: ActorContext) -> list[dict[str, Any]]:
        """Return batch-level FEFO expiry projections and rescue directives."""
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        today = self._clock.today()
        facilities = self._repo.list_facilities()
        medicines = self._repo.list_medicines()
        if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
            facilities = tuple(f for f in facilities if f.id == actor.facility_id)

        results: list[dict[str, Any]] = []
        for fac in facilities:
            for med in medicines:
                batches = self._repo.list_batches(fac.id, med.id)
                if not batches:
                    continue
                daily_demand, _, _, _ = self._repo.get_position_meta(fac.id, med.id)
                fefo = simulate_fefo_expiry(
                    fac.id, med.id, batches, daily_demand, today, med.horizon_days, med.unit_cost
                )
                results.append(
                    {
                        "facility_id": str(fac.id),
                        "facility_code": fac.code,
                        "facility_name": fac.name,
                        "medicine_id": str(med.id),
                        "medicine_sku": med.sku,
                        "medicine_name": med.name,
                        "horizon_days": fefo.horizon_days,
                        "total_projected_expired_base": fefo.total_projected_expired_base,
                        "total_wastage_value_inr": fefo.total_wastage_value_inr,
                        "batches": [
                            {
                                "batch_id": str(bp.batch_id),
                                "batch_number": bp.batch_number,
                                "expiry_date": bp.expiry_date.isoformat(),
                                "days_to_expiry": bp.days_to_expiry,
                                "initial_unreserved_base": bp.initial_unreserved_base,
                                "projected_dispensed_base": bp.projected_dispensed_base,
                                "projected_expired_base": bp.projected_expired_base,
                                "projected_wastage_value_inr": bp.projected_wastage_value_inr,
                                "directive": bp.directive.value,
                            }
                            for bp in fefo.batch_projections
                        ],
                    }
                )
        return results

    def _persist_transfer_proposals(
        self,
        *,
        fixture_id: str,
        medicines: tuple[Medicine, ...],
        opt: TwoStageOptimizationResult,
        states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]],
        fac_by_id: dict[UUID, Facility],
        actor: ActorContext,
        now: datetime,
        force_full: bool,
    ) -> tuple[int, dict[tuple[UUID, UUID], int]]:
        closed_states = {
            TransferStatus.EXPIRED,
            TransferStatus.REJECTED,
            TransferStatus.CANCELLED,
        }
        existing_keys = {
            (t.medicine_id, t.from_facility_id, t.to_facility_id, t.batch_id)
            for t, _ in self._repo.list_transfers(fixture_id)
            if t.status not in closed_states
        }
        inbound_by_fac_med: dict[tuple[UUID, UUID], int] = {}
        created_transfers = 0

        for med in medicines:
            s1 = opt.stage1_by_medicine.get(med.id)
            if s1 is None:
                continue
            med_states = {s.facility.id: s for s in states_by_med.get(med.id, ())}
            for tr in s1.transfers:
                key = (tr.to_facility_id, med.id)
                inbound_by_fac_med[key] = inbound_by_fac_med.get(key, 0) + tr.quantity_base
                dedup_key = (med.id, tr.from_facility_id, tr.to_facility_id, tr.batch_id)
                if force_full or dedup_key not in existing_keys:
                    self._persist_single_transfer(
                        fixture_id, med, tr, med_states, fac_by_id, actor, now
                    )
                    created_transfers += 1
        return created_transfers, inbound_by_fac_med

    def _persist_single_transfer(
        self,
        fixture_id: str,
        med: Medicine,
        tr: CandidateTransfer,
        med_states: dict[UUID, FacilityMedicineState],
        fac_by_id: dict[UUID, Facility],
        actor: ActorContext,
        now: datetime,
    ) -> None:
        donor_st = med_states[tr.from_facility_id]
        dest_st = med_states[tr.to_facility_id]
        batch = next(b for b in donor_st.batches if b.id == tr.batch_id)
        relay_fac = fac_by_id[tr.via_relay_facility_id] if tr.via_relay_facility_id else None
        ev = build_transfer_evidence(
            med=med,
            transfer=tr,
            donor_st=donor_st,
            dest_st=dest_st,
            batch=batch,
            relay_fac=relay_fac,
            today=now.date(),
        )
        pos_locked, batches_locked = reserve_batch_stock(
            donor_st.position, donor_st.batches, batch.id, tr.quantity_base
        )
        med_states[tr.from_facility_id] = replace(
            donor_st, position=pos_locked, batches=batches_locked
        )
        self._repo.save_stock_position(
            pos_locked, donor_st.daily_demand, donor_st.safety_stock, donor_st.confidence, False
        )
        for b in batches_locked:
            self._repo.save_batch(b)

        prop = TransferProposal(
            id=uuid4(),
            fixture_id=fixture_id,
            medicine_id=med.id,
            from_facility_id=tr.from_facility_id,
            via_relay_facility_id=tr.via_relay_facility_id,
            relay_corridor_id=tr.relay_corridor_id,
            to_facility_id=tr.to_facility_id,
            batch_id=tr.batch_id,
            quantity_base=tr.quantity_base,
            received_qty_base=0,
            status=TransferStatus.PENDING_APPROVAL,
            source_stock_version=pos_locked.stock_version,
            model_version="milp-highs-v1",
            ven_class=med.ven_class,
            proposed_by=self._resolve_proposer_id(donor_st.facility, actor),
            expires_at=now + timedelta(hours=med.ven_class.approval_ttl_hours),
        )
        self._repo.save_transfer(prop, json.dumps(ev.to_dict()), now)

    def _persist_procurement_proposals(
        self,
        *,
        fixture_id: str,
        medicines: tuple[Medicine, ...],
        states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]],
        inbound_by_fac_med: dict[tuple[UUID, UUID], int],
        fac_by_id: dict[UUID, Facility],
        actor: ActorContext,
    ) -> int:
        candidates = [
            ProcurementCandidate(
                facility_id=st.facility.id,
                medicine=med,
                on_hand_base=st.position.on_hand_base,
                in_transit_base=st.position.in_transit_base,
                inbound_transfer_offset=inbound_by_fac_med.get((st.facility.id, med.id), 0),
                daily_demand=st.daily_demand,
                safety_stock=st.safety_stock,
                stockout_probability=0.9,
            )
            for med in medicines
            for st in states_by_med.get(med.id, ())
        ]
        proc_recs = plan_transfer_before_buy_knapsack(tuple(candidates), 100000.0)
        for rec in proc_recs:
            self._repo.save_procurement(
                StoredProcurementProposal(
                    id=uuid4(),
                    fixture_id=fixture_id,
                    facility_id=rec.facility_id,
                    medicine_id=rec.medicine_id,
                    recommended_qty_base=rec.recommended_qty_base,
                    inbound_transfer_offset=rec.inbound_transfer_offset,
                    total_cost=rec.total_cost,
                    savings_inr=rec.procurement_savings_inr,
                    status=ProcurementStatus.PENDING_APPROVAL,
                    source_stock_version=1,
                    proposed_by=self._resolve_proposer_id(fac_by_id.get(rec.facility_id), actor),
                    approved_by=None,
                    evidence_json=json.dumps(asdict(rec), default=str),
                )
            )
        return len(proc_recs)

    def _execute_recompute(
        self, actor: ActorContext, *, force_full: bool = False
    ) -> dict[str, Any]:
        """Run FEFO + Two-Stage MILP + Transfer-Before-Buy Knapsack and persist read models."""
        now = self._clock.now()
        fixture_id = self._repo.get_active_fixture_id()
        facilities = self._repo.list_facilities()
        fac_by_id = {f.id: f for f in facilities}
        medicines = self._repo.list_medicines()

        states_by_med, summary_rows = self._collect_states_by_medicine(
            facilities, medicines, now.date(), include_fefo=True
        )
        self._repo.replace_risk_summaries(fixture_id, tuple(summary_rows))

        opt = run_two_stage_optimization(
            medicines=medicines,
            states_by_med=states_by_med,
            direct_lanes=self._repo.list_lanes(),
            relay_corridors=self._repo.list_relay_corridors(),
            routes=self._repo.list_routes(),
            facilities_by_id=fac_by_id,
            today=now.date(),
            solver=self._solver,
        )
        created_transfers, inbound = self._persist_transfer_proposals(
            fixture_id=fixture_id,
            medicines=medicines,
            opt=opt,
            states_by_med=states_by_med,
            fac_by_id=fac_by_id,
            actor=actor,
            now=now,
            force_full=force_full,
        )
        created_procurement = self._persist_procurement_proposals(
            fixture_id=fixture_id,
            medicines=medicines,
            states_by_med=states_by_med,
            inbound_by_fac_med=inbound,
            fac_by_id=fac_by_id,
            actor=actor,
        )
        self._repo.commit()
        return {
            "summary_rows": len(summary_rows),
            "transfers_created": created_transfers,
            "procurement_created": created_procurement,
        }

    def recompute_intelligence(
        self, actor: ActorContext, force_full: bool = False
    ) -> dict[str, Any]:
        """Run FEFO + Two-Stage MILP + Transfer-Before-Buy Knapsack and refresh read models."""
        authorize(actor, Action.RUN_RECOMPUTE, ResourceContext(region=actor.region))
        return self._execute_recompute(actor, force_full=force_full)

    def update_facility_position(
        self,
        actor: ActorContext,
        *,
        facility_id: UUID,
        medicine_id: UUID,
        on_hand_base: int,
        daily_demand: float,
        safety_stock: int,
        reference_id: str = "MANUAL_POSITION_UPDATE",
    ) -> dict[str, Any]:
        """Update facility stock on-hand via ledger adjustment and set demand/safety targets."""
        fac = self._repo.get_facility(facility_id)
        if fac is None:
            raise NotFoundError("FACILITY_NOT_FOUND", "Facility not found.")
        authorize(
            actor,
            Action.UPDATE_FACILITY_POSITION,
            ResourceContext(region=fac.region, facility_id=fac.id),
        )
        med = self._repo.get_medicine(medicine_id)
        if med is None:
            raise NotFoundError("MEDICINE_NOT_FOUND", "Medicine not found.")

        now = self._clock.now()
        existing = self._repo.get_stock_position(facility_id, medicine_id)
        pos = existing or StockPosition(
            facility_id=facility_id,
            medicine_id=medicine_id,
            stock_version=1,
            on_hand_base=0,
            reserved_base=0,
            in_transit_base=0,
            quarantined_base=0,
            last_count_at=now,
        )
        prev_on_hand = pos.on_hand_base
        prev_demand, prev_safety, prev_conf, _ = self._repo.get_position_meta(
            facility_id, medicine_id
        )
        batches = self._repo.list_batches(facility_id, medicine_id)
        delta = on_hand_base - prev_on_hand

        if delta != 0:
            if delta > 0 and not batches:
                batches = (
                    InventoryBatch(
                        id=uuid4(),
                        facility_id=facility_id,
                        medicine_id=medicine_id,
                        batch_number=f"{fac.code}-{med.sku}-01",
                        on_hand_base=0,
                        reserved_base=0,
                        expiry_date=now.date() + timedelta(days=180),
                    ),
                )
            ev = LedgerEvent(
                id=uuid4(),
                facility_id=facility_id,
                medicine_id=medicine_id,
                batch_id=batches[0].id if batches else None,
                movement_type=MovementType.ADJUSTMENT,
                quantity_delta_base=delta,
                reference_id=reference_id[:120],
                idempotency_key=f"pos-update:{uuid4()}",
                client_occurred_at=now,
                server_recorded_at=now,
            )
            pos, batches, recorded_ev = apply_ledger_event(pos, batches, ev)
            self._repo.append_ledger_event(recorded_ev)
            for b in batches:
                self._repo.save_batch(b)

        self._repo.save_stock_position(
            pos, float(daily_demand), int(safety_stock), prev_conf, is_dirty=True
        )
        self._audit(
            actor,
            "UPDATE_FACILITY_POSITION",
            "STOCK_POSITION",
            medicine_id,
            {
                "facility_id": str(facility_id),
                "facility_code": fac.code,
                "medicine_sku": med.sku,
                "prev_on_hand": prev_on_hand,
                "new_on_hand": pos.on_hand_base,
                "prev_daily_demand": prev_demand,
                "new_daily_demand": float(daily_demand),
                "prev_safety_stock": prev_safety,
                "new_safety_stock": int(safety_stock),
            },
            now,
        )
        recompute_out = self._execute_recompute(actor, force_full=True)
        return {
            "facility_id": str(facility_id),
            "facility_code": fac.code,
            "medicine_id": str(medicine_id),
            "medicine_sku": med.sku,
            "on_hand_base": pos.on_hand_base,
            "daily_demand": float(daily_demand),
            "safety_stock": int(safety_stock),
            **recompute_out,
        }

    def create_medicine_with_stock(
        self,
        actor: ActorContext,
        *,
        sku: str,
        name: str,
        inn_group: str,
        base_unit: str,
        ven_class: str,
        requires_cold_chain: bool,
        unit_cost: float,
        moq_base_units: int,
        facility_id: UUID,
        initial_stock_base: int,
        daily_demand: float,
        safety_stock: int,
        batch_number: str,
        expiry_days: int,
    ) -> dict[str, Any]:
        """Register a new medicine SKU with opening facility stock and trigger recompute."""
        fac = self._repo.get_facility(facility_id)
        if fac is None:
            raise NotFoundError("FACILITY_NOT_FOUND", "Facility not found.")
        authorize(
            actor,
            Action.UPDATE_FACILITY_POSITION,
            ResourceContext(region=fac.region, facility_id=fac.id),
        )
        normalized_sku = sku.strip().upper()
        if any(m.sku.upper() == normalized_sku for m in self._repo.list_medicines()):
            raise ConflictError("DUPLICATE_SKU", f"Medicine SKU '{normalized_sku}' already exists.")

        med = Medicine(
            id=uuid4(),
            sku=normalized_sku,
            name=name.strip(),
            inn_group=inn_group.strip(),
            synonyms=(),
            base_unit=base_unit.strip(),
            units_per_pack=1,
            pack_label=base_unit.strip(),
            ven_class=VenClass(ven_class),
            aware_class=AwareClass.ACCESS,
            requires_cold_chain=requires_cold_chain,
            is_controlled=False,
            min_shelf_life_days=30,
            unit_cost=float(unit_cost),
            moq_base_units=int(moq_base_units),
        )
        self._repo.save_medicine(med)

        now = self._clock.now()
        batch = InventoryBatch(
            id=uuid4(),
            facility_id=facility_id,
            medicine_id=med.id,
            batch_number=batch_number.strip(),
            on_hand_base=0,
            reserved_base=0,
            expiry_date=now.date() + timedelta(days=int(expiry_days)),
        )
        pos = StockPosition(
            facility_id=facility_id,
            medicine_id=med.id,
            stock_version=1,
            on_hand_base=0,
            reserved_base=0,
            in_transit_base=0,
            quarantined_base=0,
            last_count_at=now,
        )
        batches: tuple[InventoryBatch, ...] = (batch,)
        if initial_stock_base > 0:
            ev = LedgerEvent(
                id=uuid4(),
                facility_id=facility_id,
                medicine_id=med.id,
                batch_id=batch.id,
                movement_type=MovementType.RECEIPT,
                quantity_delta_base=int(initial_stock_base),
                reference_id=f"NEW_MED:{normalized_sku}",
                idempotency_key=f"med-init:{uuid4()}",
                client_occurred_at=now,
                server_recorded_at=now,
            )
            pos, batches, recorded_ev = apply_ledger_event(pos, batches, ev)
            self._repo.append_ledger_event(recorded_ev)
        for b in batches:
            self._repo.save_batch(b)

        self._repo.save_stock_position(
            pos, float(daily_demand), int(safety_stock), 0.95, is_dirty=True
        )
        self._audit(
            actor,
            "CREATE_MEDICINE",
            "MEDICINE",
            med.id,
            {
                "sku": med.sku,
                "name": med.name,
                "facility_code": fac.code,
                "initial_stock_base": pos.on_hand_base,
                "daily_demand": float(daily_demand),
            },
            now,
        )
        recompute_out = self._execute_recompute(actor, force_full=True)
        return {
            "id": str(med.id),
            "sku": med.sku,
            "name": med.name,
            "facility_code": fac.code,
            "on_hand_base": pos.on_hand_base,
            "daily_demand": float(daily_demand),
            "safety_stock": int(safety_stock),
            **recompute_out,
        }

    def record_ledger_event(
        self,
        actor: ActorContext,
        *,
        facility_id: UUID,
        medicine_id: UUID,
        batch_id: UUID | None,
        movement_type: MovementType,
        quantity_delta_base: int,
        reference_id: str,
        idempotency_key: str,
        client_occurred_at: Any,
    ) -> dict[str, Any]:
        """Record append-only stock movement with idempotency and collision quarantine."""
        fac = self._repo.get_facility(facility_id)
        if fac is None:
            raise NotFoundError("FACILITY_NOT_FOUND", "Facility not found.")
        authorize(
            actor,
            Action.POST_LEDGER_EVENT,
            ResourceContext(region=fac.region, facility_id=fac.id),
        )
        cached = self._repo.get_idempotency_response(idempotency_key, "ledger:events")
        if cached is not None:
            return dict(json.loads(cached[1]))

        pos = self._repo.get_stock_position(facility_id, medicine_id)
        if pos is None:
            raise NotFoundError("POSITION_NOT_FOUND", "Stock position not found.")
        batches = self._repo.list_batches(facility_id, medicine_id)
        now = self._clock.now()
        ev = LedgerEvent(
            id=uuid4(),
            facility_id=facility_id,
            medicine_id=medicine_id,
            batch_id=batch_id or (batches[0].id if batches else None),
            movement_type=movement_type,
            quantity_delta_base=quantity_delta_base,
            reference_id=reference_id[:120],
            idempotency_key=idempotency_key,
            client_occurred_at=client_occurred_at,
            server_recorded_at=now,
        )
        new_pos, new_batches, recorded_ev = apply_ledger_event(pos, batches, ev)
        daily_demand, safety_stock, confidence, _ = self._repo.get_position_meta(
            facility_id, medicine_id
        )
        stale = assess_staleness(
            new_pos.on_hand_base,
            0,
            0.0,
            new_pos.last_count_at,
            now,
            uncensored_history_days=30,
            has_negative_collision=new_pos.has_negative_collision,
            confidence_override=0.35 if recorded_ev.is_negative_collision else confidence,
        )
        self._repo.append_ledger_event(recorded_ev)
        self._repo.save_stock_position(
            new_pos, daily_demand, safety_stock, stale.confidence, is_dirty=True
        )
        for b in new_batches:
            self._repo.save_batch(b)
        self._audit(
            actor,
            f"LEDGER_{movement_type.value}",
            "STOCK_POSITION",
            medicine_id,
            {
                "facility_id": str(facility_id),
                "delta": quantity_delta_base,
                "stock_version": new_pos.stock_version,
                "negative_collision": recorded_ev.is_negative_collision,
            },
            now,
            severity="WARNING" if recorded_ev.is_negative_collision else "INFO",
        )
        resp = {
            "event_id": str(recorded_ev.id),
            "stock_version": new_pos.stock_version,
            "on_hand_base": new_pos.on_hand_base,
            "outbound_frozen": new_pos.outbound_frozen,
            "is_negative_collision": recorded_ev.is_negative_collision,
            "recommended_action": stale.recommended_action,
        }
        self._repo.save_idempotency_response(
            idempotency_key, "ledger:events", 201, json.dumps(resp), now
        )
        self._repo.commit()
        return resp

    def list_transfers_view(self, actor: ActorContext, lang: str = "en") -> list[dict[str, Any]]:
        """List transfer proposals scoped by actor role and facility."""
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        fixture_id = self._repo.get_active_fixture_id()
        items = self._repo.list_transfers(fixture_id)
        if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
            items = tuple(
                i
                for i in items
                if i[0].from_facility_id == actor.facility_id
                or i[0].to_facility_id == actor.facility_id
            )
        facs = {f.id: f for f in self._repo.list_facilities()}
        meds = {m.id: m for m in self._repo.list_medicines()}
        return [
            {
                "id": str(prop.id),
                "fixture_id": prop.fixture_id,
                "medicine_id": str(prop.medicine_id),
                "medicine_sku": meds[prop.medicine_id].sku if prop.medicine_id in meds else "",
                "medicine_name": meds[prop.medicine_id].name if prop.medicine_id in meds else "",
                "from_facility_id": str(prop.from_facility_id),
                "from_facility_code": (
                    facs[prop.from_facility_id].code if prop.from_facility_id in facs else ""
                ),
                "to_facility_id": str(prop.to_facility_id),
                "to_facility_code": (
                    facs[prop.to_facility_id].code if prop.to_facility_id in facs else ""
                ),
                "via_relay_facility_id": str(prop.via_relay_facility_id)
                if prop.via_relay_facility_id
                else None,
                "batch_id": str(prop.batch_id),
                "quantity_base": prop.quantity_base,
                "received_qty_base": prop.received_qty_base,
                "status": prop.status.value,
                "source_stock_version": prop.source_stock_version,
                "proposed_by": str(prop.proposed_by),
                "approved_by": str(prop.approved_by) if prop.approved_by else None,
                "is_break_glass": prop.is_break_glass,
                "break_glass_reason": prop.break_glass_reason,
                "expires_at": prop.expires_at.isoformat() if prop.expires_at else None,
                "evidence": (ev_raw := json.loads(ev_json) if ev_json else {}),
                "narrative": render_narrative_from_json(ev_raw, lang),
            }
            for prop, ev_json in items
        ]

    def create_step_up_challenge(self, actor: ActorContext, transfer_id: UUID) -> dict[str, Any]:
        """Issue proposal-bound in-app single-use step-up code (Erratum #4: never SMS)."""
        prop, _ = self._require_transfer_and_auth(actor, transfer_id, Action.STEP_UP_TRANSFER)
        try:
            check_segregation_of_duties(actor, prop.proposed_by)
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc

        now = self._clock.now()
        code = generate_single_use_approval_code()
        digest = compute_proposal_challenge_digest(
            prop.id, prop.quantity_base, prop.source_stock_version
        )
        self._repo.save_step_up_challenge(
            StoredStepUpChallenge(
                id=uuid4(),
                proposal_id=prop.id,
                actor_id=actor.id,
                challenge_digest=digest,
                code_hash=hash_token(code),
                expires_at=now + timedelta(minutes=5),
                consumed_at=None,
            )
        )
        self._audit(
            actor,
            "STEP_UP_CHALLENGE_ISSUED",
            "TRANSFER_PROPOSAL",
            prop.id,
            {"challenge_digest": digest, "delivery": "IN_APP"},
            now,
        )
        self._repo.commit()
        return {
            "proposal_id": str(prop.id),
            "challenge_digest": digest,
            "single_use_code": code,
            "delivery_channel": "IN_APP",
            "expires_in_seconds": 300,
        }

    def _verify_step_up_or_forbid(
        self,
        actor: ActorContext,
        prop: TransferProposal,
        now: datetime,
        step_up_code: str | None,
        webauthn_signature_b64: str | None,
    ) -> None:
        verified = False
        if webauthn_signature_b64:
            user = self._repo.get_user_by_id(actor.id)
            digest = compute_proposal_challenge_digest(
                prop.id, prop.quantity_base, prop.source_stock_version
            )
            if user and user.webauthn_public_key_pem:
                verified = verify_webauthn_p256_assertion(
                    user.webauthn_public_key_pem, digest, webauthn_signature_b64
                )
        elif step_up_code:
            ch = self._repo.get_latest_step_up_challenge(prop.id, actor.id)
            if (
                ch is not None
                and ch.consumed_at is None
                and now <= ch.expires_at
                and verify_constant_time(ch.code_hash, step_up_code)
            ):
                self._repo.consume_step_up_challenge(ch.id, now)
                verified = True
        if not verified:
            raise ForbiddenError(
                "STEP_UP_REQUIRED",
                "Valid proposal-bound single-use code or WebAuthn signature required.",
            )

    def approve_transfer_action(
        self,
        actor: ActorContext,
        transfer_id: UUID,
        *,
        step_up_code: str | None = None,
        webauthn_signature_b64: str | None = None,
    ) -> dict[str, Any]:
        """Approve PENDING_APPROVAL transfer with SoD, step-up, and TOCTOU revalidation."""
        prop, ev_json = self._require_transfer_and_auth(actor, transfer_id, Action.APPROVE_TRANSFER)
        try:
            check_segregation_of_duties(actor, prop.proposed_by)
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc

        now = self._clock.now()
        self._verify_step_up_or_forbid(actor, prop, now, step_up_code, webauthn_signature_b64)
        pos, batch, med, d_dem, s_stock, conf = self._require_source_inventory(prop)
        try:
            next_prop = approve_transfer(
                prop, actor, pos, batch, d_dem, s_stock, med.horizon_days, conf, now
            )
        except GovernanceViolation as exc:
            raise ConflictError(exc.code, exc.message) from exc

        if next_prop.status is TransferStatus.EXPIRED:
            batches = self._repo.list_batches(prop.from_facility_id, prop.medicine_id)
            rel_pos, rel_batches = release_batch_reservation(
                pos, batches, batch.id, prop.quantity_base
            )
            self._repo.save_stock_position(rel_pos, d_dem, s_stock, conf, True)
            for b in rel_batches:
                self._repo.save_batch(b)

        self._repo.save_transfer(next_prop, ev_json, now)
        self._audit(
            actor,
            f"TRANSFER_{next_prop.status.value}",
            "TRANSFER_PROPOSAL",
            next_prop.id,
            {"quantity_base": next_prop.quantity_base, "reason": next_prop.break_glass_reason},
            now,
            severity="WARNING" if next_prop.status is TransferStatus.EXPIRED else "INFO",
        )
        self._repo.commit()
        return {
            "id": str(next_prop.id),
            "status": next_prop.status.value,
            "reason": next_prop.break_glass_reason,
        }

    def break_glass_approve_action(
        self,
        actor: ActorContext,
        transfer_id: UUID,
        *,
        cosigner_username: str,
        cosigner_password: str,
        reason: str,
    ) -> dict[str, Any]:
        """Break-glass dual-signature override: FACILITY_MANAGER + REGIONAL_APPROVER only."""
        prop, ev_json = self._require_transfer_and_auth(
            actor, transfer_id, Action.BREAK_GLASS_APPROVE
        )
        cosigner_user = self._repo.get_user_by_username(cosigner_username)
        if cosigner_user is None or not verify_password(
            cosigner_password, cosigner_user.password_hash
        ):
            raise ForbiddenError("COSIGNER_AUTH_FAILED", "Co-signer credentials invalid.")
        cosigner_ctx = ActorContext(
            id=cosigner_user.id,
            username=cosigner_user.username,
            role=cosigner_user.role,
            facility_id=cosigner_user.facility_id,
            region=cosigner_user.region,
            delegated_from_id=self._repo.get_delegated_from_user_id(cosigner_user.id),
        )
        now = self._clock.now()
        pos, batch, med, d_dem, s_stock, conf = self._require_source_inventory(prop)
        try:
            next_prop = approve_break_glass(
                prop,
                actor,
                cosigner_ctx,
                reason,
                pos,
                batch,
                d_dem,
                s_stock,
                med.horizon_days,
                conf,
                now,
            )
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc

        self._repo.save_transfer(next_prop, ev_json, now)
        self._audit(
            actor,
            "TRANSFER_BREAK_GLASS_APPROVED",
            "TRANSFER_PROPOSAL",
            next_prop.id,
            {
                "cosigner_id": str(cosigner_ctx.id),
                "cosigner_role": cosigner_ctx.role.value,
                "reason": reason,
            },
            now,
            severity="CRITICAL",
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value, "is_break_glass": True}

    def donor_confirm_action(self, actor: ActorContext, transfer_id: UUID) -> dict[str, Any]:
        """Donor pharmacist confirms physical batch availability."""
        prop, ev_json = self._require_transfer_and_auth(
            actor, transfer_id, Action.DONOR_CONFIRM_TRANSFER
        )
        try:
            next_prop = donor_confirm_transfer(prop, actor)
        except GovernanceViolation as exc:
            raise ConflictError(exc.code, exc.message) from exc
        now = self._clock.now()
        self._repo.save_transfer(next_prop, ev_json, now)
        self._audit(
            actor,
            "TRANSFER_DONOR_CONFIRMED",
            "TRANSFER_PROPOSAL",
            next_prop.id,
            {"batch_id": str(next_prop.batch_id)},
            now,
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value}

    def dispatch_action(self, actor: ActorContext, transfer_id: UUID) -> dict[str, Any]:
        """Revalidate hard invariants, post TRANSFER_OUT, and transition to DISPATCHED."""
        prop, ev_json = self._require_transfer_and_auth(
            actor, transfer_id, Action.DISPATCH_TRANSFER
        )
        now = self._clock.now()
        pos, batch, med, d_dem, s_stock, conf = self._require_source_inventory(prop)
        try:
            next_prop = dispatch_transfer(
                prop, actor, pos, batch, d_dem, s_stock, med.horizon_days, conf, now
            )
        except GovernanceViolation as exc:
            raise ConflictError(exc.code, exc.message) from exc

        batches = self._repo.list_batches(prop.from_facility_id, prop.medicine_id)
        rel_pos, rel_batches = release_batch_reservation(pos, batches, batch.id, prop.quantity_base)
        if next_prop.status is TransferStatus.DISPATCHED:
            ev = LedgerEvent(
                id=uuid4(),
                facility_id=prop.from_facility_id,
                medicine_id=prop.medicine_id,
                batch_id=batch.id,
                movement_type=MovementType.TRANSFER_OUT,
                quantity_delta_base=-prop.quantity_base,
                reference_id=f"TRF-{prop.id}",
                idempotency_key=f"dispatch-{prop.id}",
                client_occurred_at=now,
                server_recorded_at=now,
            )
            rel_pos, rel_batches, rec_ev = apply_ledger_event(rel_pos, rel_batches, ev)
            self._repo.append_ledger_event(rec_ev)

            dest_pos = self._repo.get_stock_position(prop.to_facility_id, prop.medicine_id)
            if dest_pos is not None:
                dest_dem, dest_ss, dest_conf, _ = self._repo.get_position_meta(
                    prop.to_facility_id, prop.medicine_id
                )
                self._repo.save_stock_position(
                    replace(
                        dest_pos,
                        in_transit_base=dest_pos.in_transit_base + prop.quantity_base,
                        stock_version=dest_pos.stock_version + 1,
                    ),
                    dest_dem,
                    dest_ss,
                    dest_conf,
                    True,
                )

        self._repo.save_stock_position(rel_pos, d_dem, s_stock, conf, True)
        for b in rel_batches:
            self._repo.save_batch(b)
        self._repo.save_transfer(next_prop, ev_json, now)
        self._audit(
            actor,
            f"TRANSFER_{next_prop.status.value}",
            "TRANSFER_PROPOSAL",
            next_prop.id,
            {"quantity_base": next_prop.quantity_base},
            now,
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value}

    def receive_action(
        self, actor: ActorContext, transfer_id: UUID, received_qty_base: int
    ) -> dict[str, Any]:
        """Destination pharmacist confirms full or partial receipt."""
        prop, ev_json = self._require_transfer_and_auth(
            actor, transfer_id, Action.RECEIVE_TRANSFER, scope_recipient=True
        )
        try:
            next_prop = receive_transfer(prop, actor, received_qty_base)
        except GovernanceViolation as exc:
            raise UnprocessableError(exc.code, exc.message) from exc

        now = self._clock.now()
        dest_pos = self._repo.get_stock_position(prop.to_facility_id, prop.medicine_id)
        if dest_pos is not None:
            self._apply_receipt_ledger(prop, dest_pos, received_qty_base, now)

        self._repo.save_transfer(next_prop, ev_json, now)
        self._audit(
            actor,
            f"TRANSFER_{next_prop.status.value}",
            "TRANSFER_PROPOSAL",
            next_prop.id,
            {"received_qty_base": received_qty_base},
            now,
            severity="WARNING" if next_prop.status is TransferStatus.PARTIALLY_RECEIVED else "INFO",
        )
        self._repo.commit()
        return {
            "id": str(next_prop.id),
            "status": next_prop.status.value,
            "received_qty_base": received_qty_base,
        }

    def _apply_receipt_ledger(
        self,
        prop: TransferProposal,
        dest_pos: StockPosition,
        received_qty_base: int,
        now: datetime,
    ) -> None:
        batches = self._repo.list_batches(prop.to_facility_id, prop.medicine_id)
        ev_in = LedgerEvent(
            id=uuid4(),
            facility_id=prop.to_facility_id,
            medicine_id=prop.medicine_id,
            batch_id=batches[0].id if batches else None,
            movement_type=MovementType.TRANSFER_IN,
            quantity_delta_base=received_qty_base,
            reference_id=f"TRF-{prop.id}",
            idempotency_key=f"recv-in-{prop.id}",
            client_occurred_at=now,
            server_recorded_at=now,
        )
        dest_pos, batches, rec_in = apply_ledger_event(dest_pos, batches, ev_in)
        self._repo.append_ledger_event(rec_in)

        shortfall = prop.quantity_base - received_qty_base
        if shortfall > 0:
            ev_wo = LedgerEvent(
                id=uuid4(),
                facility_id=prop.to_facility_id,
                medicine_id=prop.medicine_id,
                batch_id=None,
                movement_type=MovementType.IN_TRANSIT_WRITE_OFF,
                quantity_delta_base=-shortfall,
                reference_id=f"TRF-SHORT-{prop.id}",
                idempotency_key=f"recv-wo-{prop.id}",
                client_occurred_at=now,
                server_recorded_at=now,
            )
            dest_pos, batches, rec_wo = apply_ledger_event(dest_pos, batches, ev_wo)
            self._repo.append_ledger_event(rec_wo)

        d_dem, d_ss, d_conf, _ = self._repo.get_position_meta(
            prop.to_facility_id, prop.medicine_id
        )
        self._repo.save_stock_position(dest_pos, d_dem, d_ss, d_conf, True)
        for b in batches:
            self._repo.save_batch(b)

    def list_procurement_view(self, actor: ActorContext) -> list[dict[str, Any]]:
        """List transfer-before-buy procurement proposals."""
        authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
        fixture_id = self._repo.get_active_fixture_id()
        items = self._repo.list_procurement(fixture_id)
        if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
            items = tuple(p for p in items if p.facility_id == actor.facility_id)
        return [
            {
                "id": str(p.id),
                "facility_id": str(p.facility_id),
                "medicine_id": str(p.medicine_id),
                "recommended_qty_base": p.recommended_qty_base,
                "inbound_transfer_offset": p.inbound_transfer_offset,
                "total_cost": p.total_cost,
                "savings_inr": p.savings_inr,
                "status": p.status.value,
                "proposed_by": str(p.proposed_by),
                "approved_by": str(p.approved_by) if p.approved_by else None,
            }
            for p in items
        ]

    def approve_procurement_action(
        self, actor: ActorContext, procurement_id: UUID
    ) -> dict[str, Any]:
        """Approve procurement proposal with SoD check."""
        proc = self._repo.get_procurement(procurement_id)
        if proc is None:
            raise NotFoundError("PROCUREMENT_NOT_FOUND", "Procurement proposal not found.")
        fac = self._repo.get_facility(proc.facility_id)
        authorize(
            actor,
            Action.APPROVE_PROCUREMENT,
            ResourceContext(region=fac.region if fac else None),
        )
        try:
            check_segregation_of_duties(actor, proc.proposed_by)
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc
        if proc.status is not ProcurementStatus.PENDING_APPROVAL:
            raise ConflictError("INVALID_STATE", "Procurement not pending approval.")
        updated = replace(proc, status=ProcurementStatus.APPROVED, approved_by=actor.id)
        now = self._clock.now()
        self._repo.save_procurement(updated)
        self._audit(
            actor,
            "PROCUREMENT_APPROVED",
            "PROCUREMENT_PROPOSAL",
            updated.id,
            {"recommended_qty_base": updated.recommended_qty_base},
            now,
        )
        self._repo.commit()
        return {"id": str(updated.id), "status": updated.status.value}

    def run_what_if(
        self,
        actor: ActorContext,
        outbreak_surge_pct: float,
        lead_time_delay_days: float,
    ) -> dict[str, Any]:
        """Execute DB-rate-limited counterfactual What-If crisis simulation."""
        authorize(actor, Action.RUN_WHAT_IF, ResourceContext(region=actor.region))
        now = self._clock.now()
        if not self._repo.consume_rate_limit_token(f"whatif:{actor.id}", 15, 0.5, now):
            raise RateLimitedError("WHAT_IF_QUOTA_EXCEEDED", "What-If rate limit exceeded.")

        facilities = self._repo.list_facilities()
        fac_by_id = {f.id: f for f in facilities}
        medicines = self._repo.list_medicines()
        med_by_id = {m.id: m for m in medicines}
        states_by_med, _ = self._collect_states_by_medicine(
            facilities, medicines, now.date(), include_fefo=False
        )

        sim = run_what_if_simulation(
            medicines=medicines,
            baseline_states_by_med=states_by_med,
            base_lead_time=LeadTimeStats(7.0, 2.25, 10),
            direct_lanes=self._repo.list_lanes(),
            relay_corridors=self._repo.list_relay_corridors(),
            routes=self._repo.list_routes(),
            facilities_by_id=fac_by_id,
            today=now.date(),
            solver=self._solver,
            scenario=WhatIfScenarioInput(
                outbreak_surge_pct=outbreak_surge_pct,
                lead_time_delay_days=lead_time_delay_days,
            ),
        )
        return {
            "outbreak_surge_pct": outbreak_surge_pct,
            "lead_time_delay_days": lead_time_delay_days,
            "impacts": [
                {
                    "facility_code": imp.facility_code,
                    "medicine_sku": med_by_id[imp.medicine_id].sku,
                    "baseline_dos": imp.baseline_dos,
                    "simulated_dos": imp.simulated_dos,
                    "baseline_safety_stock": imp.baseline_safety_stock,
                    "simulated_safety_stock": imp.simulated_safety_stock,
                }
                for imp in sim.impacts
            ],
            "simulated_transfers": [
                {
                    "medicine_sku": med_by_id[tr.medicine_id].sku,
                    "from": fac_by_id[tr.from_facility_id].code,
                    "to": fac_by_id[tr.to_facility_id].code,
                    "via": fac_by_id[tr.via_relay_facility_id].code
                    if tr.via_relay_facility_id
                    else None,
                    "quantity_base": tr.quantity_base,
                }
                for s1 in sim.optimization.stage1_by_medicine.values()
                for tr in s1.transfers
            ],
        }

    def verify_audit_integrity(self, actor: ActorContext) -> dict[str, Any]:
        """Recompute SHA-256 hash chain and verify Ed25519 checkpoint."""
        authorize(actor, Action.VERIFY_AUDIT, ResourceContext(region=actor.region))
        entries = self._repo.list_audit_entries()
        checkpoint: AuditCheckpointView | None = self._repo.get_latest_audit_checkpoint()
        valid, failure_code = verify_audit_chain(entries, checkpoint)
        return {
            "valid": valid,
            "failure_code": failure_code,
            "entries_verified": len(entries),
            "latest_sequence_num": entries[-1].sequence_num if entries else 0,
            "latest_entry_hash": entries[-1].entry_hash if entries else None,
            "checkpoint_verified": bool(valid and checkpoint is not None),
        }

    def render_llm_with_verification(
        self, evidence: ExplanationEvidence, llm_candidate_text: str | None, lang: str = "en"
    ) -> tuple[str, bool]:
        """Apply strict regex numeric/entity gate over optional LLM text with template fallback."""
        if llm_candidate_text:
            ok, _ = verify_llm_narrative(llm_candidate_text, evidence)
            if ok:
                return llm_candidate_text, True
        return render_deterministic_narrative(evidence, lang), False
