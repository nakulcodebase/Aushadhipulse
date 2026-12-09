"""Use-case application service orchestrating ledger, optimizer, TOCTOU, procurement & audit."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import timedelta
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
    verify_webauthn_p256_assertion,
)
from app.domain.expiry import simulate_fefo_expiry
from app.domain.explanations import (
    AffectedBatchInfo,
    AffectedEntities,
    DataCaveat,
    ExplanationEvidence,
    ExplanationWhy,
    FeatureAttribution,
    QuantifiedImpactRange,
    RecommendedActionInfo,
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
    LedgerEvent,
    MovementType,
    apply_ledger_event,
    release_batch_reservation,
    reserve_batch_stock,
)
from app.domain.optimizer import (
    FacilityMedicineState,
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

    def switch_fixture(self, actor: ActorContext, fixture_id: str) -> dict[str, Any]:
        """Switch between Fixture A and Fixture B simulated scenarios."""
        authorize(actor, Action.SWITCH_FIXTURE, ResourceContext(region=actor.region))
        if fixture_id not in {"problem_statement_xyz", "operational_multibatch"}:
            raise UnprocessableError("UNKNOWN_FIXTURE", f"Unknown fixture_id: {fixture_id}")
        now = self._clock.now()
        self._repo.load_fixture_into_db(fixture_id, actor.id, now)
        self._repo.set_active_fixture_id(fixture_id, now)
        result = self.recompute_intelligence(actor, force_full=True)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="SWITCH_FIXTURE",
            severity="INFO",
            entity_type="FIXTURE",
            entity_id=UUID("00000000-0000-0000-0000-000000000001"),
            payload_dict={"fixture_id": fixture_id},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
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

        critical_count = sum(1 for r in rows if r.risk_level == "CRITICAL")
        total_wastage_inr = round(sum(r.projected_wastage_inr for r in rows), 2)
        pending_count = sum(1 for t, _ in transfers if t.status is TransferStatus.PENDING_APPROVAL)
        savings_inr = round(sum(p.savings_inr for p in procurement), 2)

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
                "critical_series_count": critical_count,
                "projected_wastage_inr": total_wastage_inr,
                "pending_transfers_count": pending_count,
                "procurement_savings_inr": savings_inr,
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
        out: list[dict[str, Any]] = []
        for r in rows:
            ev_dict = json.loads(r.evidence_json) if r.evidence_json else {}
            out.append({**asdict(r), "evidence": ev_dict, "lang": lang})
        return out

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
                    fac.id,
                    med.id,
                    batches,
                    daily_demand,
                    today,
                    med.horizon_days,
                    med.unit_cost,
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

    def recompute_intelligence(
        self, actor: ActorContext, force_full: bool = False
    ) -> dict[str, Any]:
        """Run FEFO + Two-Stage MILP + Transfer-Before-Buy Knapsack and refresh read models."""
        authorize(actor, Action.RUN_RECOMPUTE, ResourceContext(region=actor.region))
        now = self._clock.now()
        today = now.date()
        fixture_id = self._repo.get_active_fixture_id()
        facilities = self._repo.list_facilities()
        fac_by_id = {f.id: f for f in facilities}
        medicines = self._repo.list_medicines()
        lanes = self._repo.list_lanes()
        relays = self._repo.list_relay_corridors()
        routes = self._repo.list_routes()

        states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]] = {}
        summary_rows: list[RiskSummaryRow] = []

        for med in medicines:
            st_list: list[FacilityMedicineState] = []
            for fac in facilities:
                pos = self._repo.get_stock_position(fac.id, med.id)
                if pos is None:
                    continue
                daily_demand, safety_stock, confidence, _is_dirty = self._repo.get_position_meta(
                    fac.id, med.id
                )
                batches = self._repo.list_batches(fac.id, med.id)
                fefo = simulate_fefo_expiry(
                    fac.id, med.id, batches, daily_demand, today, med.horizon_days, med.unit_cost
                )
                proj_map = {
                    bp.batch_id: bp.projected_expired_base
                    for bp in fefo.batch_projections
                    if bp.projected_expired_base > 0.0
                }
                st_list.append(
                    FacilityMedicineState(
                        facility=fac,
                        position=pos,
                        batches=batches,
                        daily_demand=daily_demand,
                        safety_stock=safety_stock,
                        confidence=confidence,
                        projected_expiry_by_batch=proj_map,
                    )
                )
                dos_p50 = round(pos.on_hand_base / max(0.05, daily_demand), 2)
                dos_p10 = round(dos_p50 * 0.80, 2)
                dos_p90 = round(dos_p50 * 1.25, 2)
                risk_level = (
                    "CRITICAL"
                    if dos_p50 < 5.0
                    else ("WARNING" if dos_p50 < float(med.horizon_days) else "HEALTHY")
                )
                need_h = daily_demand * med.horizon_days + float(safety_stock)
                ratio = pos.on_hand_base / max(1.0, need_h)
                p_stockout = min(0.99, max(0.02, round(1.0 - ratio, 2)))
                risk_score = round(
                    med.ven_class.weight * p_stockout * 100.0 + fefo.total_wastage_value_inr * 0.05,
                    2,
                )
                summary_rows.append(
                    RiskSummaryRow(
                        fixture_id=fixture_id,
                        facility_id=fac.id,
                        medicine_id=med.id,
                        facility_code=fac.code,
                        facility_name=fac.name,
                        medicine_sku=med.sku,
                        medicine_name=med.name,
                        ven_class=med.ven_class.value,
                        on_hand_base=pos.on_hand_base,
                        daily_demand_p50=daily_demand,
                        dos_p10=dos_p10,
                        dos_p50=dos_p50,
                        dos_p90=dos_p90,
                        stockout_probability=p_stockout,
                        risk_level=risk_level,
                        risk_score=risk_score,
                        projected_wastage_units=fefo.total_projected_expired_base,
                        projected_wastage_inr=fefo.total_wastage_value_inr,
                        confidence=confidence,
                        outbound_frozen=pos.outbound_frozen or confidence < 0.60,
                        evidence_json=json.dumps(
                            {
                                "schema_version": "1.0",
                                "why": {
                                    "primary_driver": (
                                        "LOW_DOS_STOCKOUT_RISK"
                                        if risk_level == "CRITICAL"
                                        else "EXPIRY_OR_BUFFER_WATCH"
                                    ),
                                    "summary_code": risk_level,
                                    "feature_attributions": [
                                        {
                                            "feature": "daily_demand_p50",
                                            "contribution_units_per_day": daily_demand,
                                            "method": "MILP_BASELINE",
                                        }
                                    ],
                                },
                            }
                        ),
                    )
                )
            states_by_med[med.id] = tuple(st_list)

        self._repo.replace_risk_summaries(fixture_id, tuple(summary_rows))

        opt = run_two_stage_optimization(
            medicines=medicines,
            states_by_med=states_by_med,
            direct_lanes=lanes,
            relay_corridors=relays,
            routes=routes,
            facilities_by_id=fac_by_id,
            today=today,
            solver=self._solver,
        )

        # Build ExplanationEvidence for newly computed candidate transfers if none exist yet
        existing_transfers = self._repo.list_transfers(fixture_id)
        closed_states = {
            TransferStatus.EXPIRED,
            TransferStatus.REJECTED,
            TransferStatus.CANCELLED,
        }
        existing_keys = {
            (t.medicine_id, t.from_facility_id, t.to_facility_id, t.batch_id)
            for t, _ in existing_transfers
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
                inbound_by_fac_med[(tr.to_facility_id, med.id)] = (
                    inbound_by_fac_med.get((tr.to_facility_id, med.id), 0) + tr.quantity_base
                )
                key = (med.id, tr.from_facility_id, tr.to_facility_id, tr.batch_id)
                if not force_full and key in existing_keys:
                    continue
                donor_st = med_states[tr.from_facility_id]
                dest_st = med_states[tr.to_facility_id]
                batch = next(b for b in donor_st.batches if b.id == tr.batch_id)
                dos_b = round(dest_st.position.on_hand_base / max(0.05, dest_st.daily_demand), 1)
                dos_a = round(
                    (dest_st.position.on_hand_base + tr.quantity_base)
                    / max(0.05, dest_st.daily_demand),
                    1,
                )
                wastage_before = sum(donor_st.projected_expiry_by_batch.values())
                wastage_after = max(0.0, wastage_before - tr.donor_wastage_saved_units)
                saved_inr = round(tr.donor_wastage_saved_units * med.unit_cost, 2)
                relay_fac = (
                    fac_by_id[tr.via_relay_facility_id] if tr.via_relay_facility_id else None
                )
                corridor_str = (
                    f"{donor_st.facility.code} -> {relay_fac.code} -> {dest_st.facility.code} "
                    f"({tr.distance_km:.0f} km, {tr.transit_days}d transit)"
                    if relay_fac
                    else f"{donor_st.facility.code} -> {dest_st.facility.code} "
                    f"({tr.distance_km:.0f} km, {tr.transit_days}d transit)"
                )
                ev = ExplanationEvidence(
                    schema_version="1.0",
                    why=ExplanationWhy(
                        primary_driver=(
                            "LEAD_TIME_BREACH_WITH_EXPIRY_RESCUE"
                            if tr.donor_wastage_saved_units > 0
                            else "LEAD_TIME_STOCKOUT_MITIGATION"
                        ),
                        summary_code="OPTIMAL_TWO_STAGE_MILP",
                        feature_attributions=(
                            FeatureAttribution(
                                "recipient_daily_demand",
                                "MILP",
                                contribution_units_per_day=dest_st.daily_demand,
                            ),
                            FeatureAttribution(
                                f"donor_batch_{batch.batch_number}_days_to_expiry",
                                "FEFO_SIM",
                                value=(batch.expiry_date - today).days,
                            ),
                        ),
                    ),
                    affected_entities=AffectedEntities(
                        medicine={
                            "id": med.sku,
                            "sku": med.sku,
                            "name": med.name,
                            "ven_class": med.ven_class.value,
                        },
                        recipient_facility={
                            "id": dest_st.facility.code,
                            "name": dest_st.facility.name,
                        },
                        donor_facility={
                            "id": donor_st.facility.code,
                            "name": donor_st.facility.name,
                        },
                        relay_facility=(
                            {"id": relay_fac.code, "name": relay_fac.name} if relay_fac else None
                        ),
                        batches=(
                            AffectedBatchInfo(
                                batch.batch_number, tr.quantity_base, batch.expiry_date.isoformat()
                            ),
                        ),
                    ),
                    recommended_action=RecommendedActionInfo(
                        action_type="INTER_FACILITY_TRANSFER",
                        quantity_base=tr.quantity_base,
                        quantity_display=med.format_quantity(tr.quantity_base),
                        corridor=corridor_str,
                    ),
                    quantified_impact_range=QuantifiedImpactRange(
                        recipient_dos_before=(round(dos_b * 0.8, 1), round(dos_b * 1.25, 1)),
                        recipient_dos_after=(round(dos_a * 0.8, 1), round(dos_a * 1.25, 1)),
                        stockout_probability_before=0.94 if dos_b < 5.0 else 0.45,
                        stockout_probability_after=0.08,
                        donor_wastage_units_before=wastage_before,
                        donor_wastage_units_after=wastage_after,
                        wastage_value_saved_inr=saved_inr,
                    ),
                    data_caveats=(),
                )
                # Default proposer is donor facility manager when seeded/recomputed
                donor_mgr = self._repo.get_user_by_username(
                    f"manager_{donor_st.facility.code.split('-')[1].lower()}"
                )
                proposer_id = donor_mgr.id if donor_mgr else actor.id
                from dataclasses import replace

                pos_locked, batches_locked = reserve_batch_stock(
                    donor_st.position, donor_st.batches, batch.id, tr.quantity_base
                )
                med_states[tr.from_facility_id] = replace(
                    donor_st, position=pos_locked, batches=batches_locked
                )
                self._repo.save_stock_position(
                    pos_locked,
                    donor_st.daily_demand,
                    donor_st.safety_stock,
                    donor_st.confidence,
                    False,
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
                    proposed_by=proposer_id,
                    expires_at=now + timedelta(hours=med.ven_class.approval_ttl_hours),
                )
                self._repo.save_transfer(prop, json.dumps(ev.to_dict()), now)
                created_transfers += 1

        # Transfer-Before-Buy Procurement Knapsack
        proc_candidates: list[ProcurementCandidate] = []
        for med in medicines:
            for st in states_by_med.get(med.id, ()):
                offset = inbound_by_fac_med.get((st.facility.id, med.id), 0)
                proc_candidates.append(
                    ProcurementCandidate(
                        facility_id=st.facility.id,
                        medicine=med,
                        on_hand_base=st.position.on_hand_base,
                        in_transit_base=st.position.in_transit_base,
                        inbound_transfer_offset=offset,
                        daily_demand=st.daily_demand,
                        safety_stock=st.safety_stock,
                        stockout_probability=0.9,
                    )
                )
        proc_recs = plan_transfer_before_buy_knapsack(tuple(proc_candidates), 100000.0)
        fallback_mgr = self._repo.get_user_by_username("manager_a")
        actor_in_db = self._repo.get_user_by_id(actor.id)
        for rec in proc_recs:
            proc_fac = fac_by_id.get(rec.facility_id)
            fac_mgr = (
                self._repo.get_user_by_username(f"manager_{proc_fac.code.split('-')[1].lower()}")
                if proc_fac is not None and "-" in proc_fac.code
                else None
            )
            proc_proposer = (
                fac_mgr.id
                if fac_mgr is not None
                else (
                    fallback_mgr.id
                    if fallback_mgr is not None
                    else (actor_in_db.id if actor_in_db is not None else actor.id)
                )
            )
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
                    proposed_by=proc_proposer,
                    approved_by=None,
                    evidence_json=json.dumps(asdict(rec), default=str),
                )
            )
        self._repo.commit()
        return {
            "summary_rows": len(summary_rows),
            "transfers_created": created_transfers,
            "procurement_created": len(proc_recs),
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
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action=f"LEDGER_{movement_type.value}",
            severity="WARNING" if recorded_ev.is_negative_collision else "INFO",
            entity_type="STOCK_POSITION",
            entity_id=medicine_id,
            payload_dict={
                "facility_id": str(facility_id),
                "delta": quantity_delta_base,
                "stock_version": new_pos.stock_version,
                "negative_collision": recorded_ev.is_negative_collision,
            },
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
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
        out: list[dict[str, Any]] = []
        for prop, ev_json in items:
            ev_raw = json.loads(ev_json) if ev_json else {}
            narrative = self._render_narrative_from_json(ev_raw, lang)
            from_fac = facs.get(prop.from_facility_id)
            to_fac = facs.get(prop.to_facility_id)
            med = meds.get(prop.medicine_id)
            out.append(
                {
                    "id": str(prop.id),
                    "fixture_id": prop.fixture_id,
                    "medicine_id": str(prop.medicine_id),
                    "medicine_sku": med.sku if med else "",
                    "medicine_name": med.name if med else "",
                    "from_facility_id": str(prop.from_facility_id),
                    "from_facility_code": from_fac.code if from_fac else "",
                    "to_facility_id": str(prop.to_facility_id),
                    "to_facility_code": to_fac.code if to_fac else "",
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
                    "evidence": ev_raw,
                    "narrative": narrative,
                }
            )
        return out

    def _render_narrative_from_json(self, ev_raw: dict[str, Any], lang: str) -> str:
        if "affected_entities" not in ev_raw:
            return ""
        ev = ExplanationEvidence(
            schema_version=ev_raw["schema_version"],
            why=ExplanationWhy(
                primary_driver=ev_raw["why"]["primary_driver"],
                summary_code=ev_raw["why"]["summary_code"],
                feature_attributions=tuple(
                    FeatureAttribution(**fa) for fa in ev_raw["why"]["feature_attributions"]
                ),
            ),
            affected_entities=AffectedEntities(
                medicine=ev_raw["affected_entities"]["medicine"],
                recipient_facility=ev_raw["affected_entities"]["recipient_facility"],
                donor_facility=ev_raw["affected_entities"].get("donor_facility"),
                relay_facility=ev_raw["affected_entities"].get("relay_facility"),
                batches=tuple(
                    AffectedBatchInfo(**b) for b in ev_raw["affected_entities"]["batches"]
                ),
            ),
            recommended_action=RecommendedActionInfo(**ev_raw["recommended_action"]),
            quantified_impact_range=QuantifiedImpactRange(
                recipient_dos_before=(
                    float(ev_raw["quantified_impact_range"]["recipient_dos_before"][0]),
                    float(ev_raw["quantified_impact_range"]["recipient_dos_before"][1]),
                ),
                recipient_dos_after=(
                    float(ev_raw["quantified_impact_range"]["recipient_dos_after"][0]),
                    float(ev_raw["quantified_impact_range"]["recipient_dos_after"][1]),
                ),
                stockout_probability_before=ev_raw["quantified_impact_range"][
                    "stockout_probability_before"
                ],
                stockout_probability_after=ev_raw["quantified_impact_range"][
                    "stockout_probability_after"
                ],
                donor_wastage_units_before=ev_raw["quantified_impact_range"][
                    "donor_wastage_units_before"
                ],
                donor_wastage_units_after=ev_raw["quantified_impact_range"][
                    "donor_wastage_units_after"
                ],
                wastage_value_saved_inr=ev_raw["quantified_impact_range"][
                    "wastage_value_saved_inr"
                ],
            ),
            data_caveats=tuple(DataCaveat(**c) for c in ev_raw.get("data_caveats", [])),
        )
        return render_deterministic_narrative(ev, lang)

    def create_step_up_challenge(
        self, actor: ActorContext, transfer_id: UUID
    ) -> dict[str, Any]:
        """Issue proposal-bound in-app single-use step-up code (Erratum #4: never SMS)."""
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, _ = found
        from_fac = self._repo.get_facility(prop.from_facility_id)
        authorize(
            actor,
            Action.STEP_UP_TRANSFER,
            ResourceContext(region=from_fac.region if from_fac else None),
        )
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
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="STEP_UP_CHALLENGE_ISSUED",
            severity="INFO",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=prop.id,
            payload_dict={"challenge_digest": digest, "delivery": "IN_APP"},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        return {
            "proposal_id": str(prop.id),
            "challenge_digest": digest,
            "single_use_code": code,
            "delivery_channel": "IN_APP",
            "expires_in_seconds": 300,
        }

    def approve_transfer_action(
        self,
        actor: ActorContext,
        transfer_id: UUID,
        *,
        step_up_code: str | None = None,
        webauthn_signature_b64: str | None = None,
    ) -> dict[str, Any]:
        """Approve PENDING_APPROVAL transfer with SoD, step-up, and TOCTOU revalidation."""
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        from_fac = self._repo.get_facility(prop.from_facility_id)
        authorize(
            actor,
            Action.APPROVE_TRANSFER,
            ResourceContext(region=from_fac.region if from_fac else None),
        )
        try:
            check_segregation_of_duties(actor, prop.proposed_by)
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc

        now = self._clock.now()
        # Verify proposal-bound step-up (single-use code or WebAuthn P-256 signature)
        verified_step_up = False
        if webauthn_signature_b64:
            user = self._repo.get_user_by_id(actor.id)
            digest = compute_proposal_challenge_digest(
                prop.id, prop.quantity_base, prop.source_stock_version
            )
            if user and user.webauthn_public_key_pem:
                verified_step_up = verify_webauthn_p256_assertion(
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
                verified_step_up = True

        if not verified_step_up:
            raise ForbiddenError(
                "STEP_UP_REQUIRED",
                "Valid proposal-bound single-use code or WebAuthn signature required.",
            )

        pos = self._repo.get_stock_position(prop.from_facility_id, prop.medicine_id)
        batch = self._repo.get_batch(prop.batch_id)
        med = self._repo.get_medicine(prop.medicine_id)
        if pos is None or batch is None or med is None:
            raise NotFoundError("INVENTORY_NOT_FOUND", "Source inventory missing.")
        daily_demand, safety_stock, confidence, _ = self._repo.get_position_meta(
            prop.from_facility_id, prop.medicine_id
        )
        try:
            next_prop = approve_transfer(
                prop,
                actor,
                pos,
                batch,
                daily_demand,
                safety_stock,
                med.horizon_days,
                confidence,
                now,
            )
        except GovernanceViolation as exc:
            raise ConflictError(exc.code, exc.message) from exc

        if next_prop.status is TransferStatus.EXPIRED:
            batches = self._repo.list_batches(prop.from_facility_id, prop.medicine_id)
            rel_pos, rel_batches = release_batch_reservation(
                pos, batches, batch.id, prop.quantity_base
            )
            self._repo.save_stock_position(rel_pos, daily_demand, safety_stock, confidence, True)
            for b in rel_batches:
                self._repo.save_batch(b)

        self._repo.save_transfer(next_prop, ev_json, now)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action=f"TRANSFER_{next_prop.status.value}",
            severity="WARNING" if next_prop.status is TransferStatus.EXPIRED else "INFO",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=next_prop.id,
            payload_dict={
                "quantity_base": next_prop.quantity_base,
                "reason": next_prop.break_glass_reason,
            },
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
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
        from app.application.security import verify_password

        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        from_fac = self._repo.get_facility(prop.from_facility_id)
        authorize(
            actor,
            Action.BREAK_GLASS_APPROVE,
            ResourceContext(
                region=from_fac.region if from_fac else None,
                from_facility_id=prop.from_facility_id,
            ),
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
        pos = self._repo.get_stock_position(prop.from_facility_id, prop.medicine_id)
        batch = self._repo.get_batch(prop.batch_id)
        med = self._repo.get_medicine(prop.medicine_id)
        if pos is None or batch is None or med is None:
            raise NotFoundError("INVENTORY_NOT_FOUND", "Source inventory missing.")
        daily_demand, safety_stock, confidence, _ = self._repo.get_position_meta(
            prop.from_facility_id, prop.medicine_id
        )
        try:
            next_prop = approve_break_glass(
                prop,
                actor,
                cosigner_ctx,
                reason,
                pos,
                batch,
                daily_demand,
                safety_stock,
                med.horizon_days,
                confidence,
                now,
            )
        except GovernanceViolation as exc:
            raise ForbiddenError(exc.code, exc.message) from exc

        self._repo.save_transfer(next_prop, ev_json, now)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="TRANSFER_BREAK_GLASS_APPROVED",
            severity="CRITICAL",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=next_prop.id,
            payload_dict={
                "cosigner_id": str(cosigner_ctx.id),
                "cosigner_role": cosigner_ctx.role.value,
                "reason": reason,
            },
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value, "is_break_glass": True}

    def donor_confirm_action(self, actor: ActorContext, transfer_id: UUID) -> dict[str, Any]:
        """Donor pharmacist confirms physical batch availability."""
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        from_fac = self._repo.get_facility(prop.from_facility_id)
        authorize(
            actor,
            Action.DONOR_CONFIRM_TRANSFER,
            ResourceContext(
                region=from_fac.region if from_fac else None,
                from_facility_id=prop.from_facility_id,
            ),
        )
        try:
            next_prop = donor_confirm_transfer(prop, actor)
        except GovernanceViolation as exc:
            raise ConflictError(exc.code, exc.message) from exc
        now = self._clock.now()
        self._repo.save_transfer(next_prop, ev_json, now)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="TRANSFER_DONOR_CONFIRMED",
            severity="INFO",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=next_prop.id,
            payload_dict={"batch_id": str(next_prop.batch_id)},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value}

    def dispatch_action(self, actor: ActorContext, transfer_id: UUID) -> dict[str, Any]:
        """Revalidate hard invariants, post TRANSFER_OUT, and transition to DISPATCHED."""
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        from_fac = self._repo.get_facility(prop.from_facility_id)
        authorize(
            actor,
            Action.DISPATCH_TRANSFER,
            ResourceContext(
                region=from_fac.region if from_fac else None,
                from_facility_id=prop.from_facility_id,
            ),
        )
        now = self._clock.now()
        pos = self._repo.get_stock_position(prop.from_facility_id, prop.medicine_id)
        batch = self._repo.get_batch(prop.batch_id)
        med = self._repo.get_medicine(prop.medicine_id)
        if pos is None or batch is None or med is None:
            raise NotFoundError("INVENTORY_NOT_FOUND", "Source inventory missing.")
        daily_demand, safety_stock, confidence, _ = self._repo.get_position_meta(
            prop.from_facility_id, prop.medicine_id
        )
        try:
            next_prop = dispatch_transfer(
                prop,
                actor,
                pos,
                batch,
                daily_demand,
                safety_stock,
                med.horizon_days,
                confidence,
                now,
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

            # Increment destination in_transit_base
            dest_pos = self._repo.get_stock_position(prop.to_facility_id, prop.medicine_id)
            if dest_pos is not None:
                d_dem, d_ss, d_conf, _ = self._repo.get_position_meta(
                    prop.to_facility_id, prop.medicine_id
                )
                from dataclasses import replace

                self._repo.save_stock_position(
                    replace(
                        dest_pos,
                        in_transit_base=dest_pos.in_transit_base + prop.quantity_base,
                        stock_version=dest_pos.stock_version + 1,
                    ),
                    d_dem,
                    d_ss,
                    d_conf,
                    True,
                )

        self._repo.save_stock_position(rel_pos, daily_demand, safety_stock, confidence, True)
        for b in rel_batches:
            self._repo.save_batch(b)
        self._repo.save_transfer(next_prop, ev_json, now)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action=f"TRANSFER_{next_prop.status.value}",
            severity="INFO",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=next_prop.id,
            payload_dict={"quantity_base": next_prop.quantity_base},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        return {"id": str(next_prop.id), "status": next_prop.status.value}

    def receive_action(
        self, actor: ActorContext, transfer_id: UUID, received_qty_base: int
    ) -> dict[str, Any]:
        """Destination pharmacist confirms full or partial receipt."""
        found = self._repo.get_transfer(transfer_id)
        if found is None:
            raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
        prop, ev_json = found
        to_fac = self._repo.get_facility(prop.to_facility_id)
        authorize(
            actor,
            Action.RECEIVE_TRANSFER,
            ResourceContext(
                region=to_fac.region if to_fac else None,
                to_facility_id=prop.to_facility_id,
            ),
        )
        try:
            next_prop = receive_transfer(prop, actor, received_qty_base)
        except GovernanceViolation as exc:
            raise UnprocessableError(exc.code, exc.message) from exc

        now = self._clock.now()
        dest_pos = self._repo.get_stock_position(prop.to_facility_id, prop.medicine_id)
        if dest_pos is not None:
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

        self._repo.save_transfer(next_prop, ev_json, now)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action=f"TRANSFER_{next_prop.status.value}",
            severity="WARNING" if next_prop.status is TransferStatus.PARTIALLY_RECEIVED else "INFO",
            entity_type="TRANSFER_PROPOSAL",
            entity_id=next_prop.id,
            payload_dict={"received_qty_base": received_qty_base},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
        )
        self._repo.commit()
        return {
            "id": str(next_prop.id),
            "status": next_prop.status.value,
            "received_qty_base": received_qty_base,
        }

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
        from dataclasses import replace

        updated = replace(proc, status=ProcurementStatus.APPROVED, approved_by=actor.id)
        now = self._clock.now()
        self._repo.save_procurement(updated)
        self._repo.append_audit_entry(
            actor_id=actor.id,
            actor_role=actor.role.value,
            action="PROCUREMENT_APPROVED",
            severity="INFO",
            entity_type="PROCUREMENT_PROPOSAL",
            entity_id=updated.id,
            payload_dict={"recommended_qty_base": updated.recommended_qty_base},
            now=now,
            ed25519_seed_b64=self._ed25519_seed,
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
        states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]] = {}
        for med in medicines:
            st_list: list[FacilityMedicineState] = []
            for fac in facilities:
                pos = self._repo.get_stock_position(fac.id, med.id)
                if pos is None:
                    continue
                d_dem, d_ss, d_conf, _ = self._repo.get_position_meta(fac.id, med.id)
                batches = self._repo.list_batches(fac.id, med.id)
                st_list.append(
                    FacilityMedicineState(
                        facility=fac,
                        position=pos,
                        batches=batches,
                        daily_demand=d_dem,
                        safety_stock=d_ss,
                        confidence=d_conf,
                    )
                )
            states_by_med[med.id] = tuple(st_list)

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
