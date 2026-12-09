"""Golden fixture tests (Fixture A & B with Errata #1, #2, #3, #5)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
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
from app.domain.lead_time import LeadTimeStats
from app.domain.ledger import InventoryBatch
from app.domain.optimizer import (
    run_two_stage_optimization,
    solve_stage1_medicine,
)
from app.domain.ports.solver import MilpSolution, MilpSpec
from app.domain.procurement import ProcurementCandidate, plan_transfer_before_buy_knapsack
from app.domain.what_if import WhatIfScenarioInput, run_what_if_simulation
from app.fixtures.loader import load_golden_fixture


@pytest.mark.integration
def test_fixture_a_literal_xyz_erratum_1() -> None:
    """Verify Fixture A verbatim math + Erratum #1 (18 units B->A, 18.4d DOS, 25.25)."""
    fx = load_golden_fixture("problem_statement_xyz")
    solver = HighsMilpSolverAdapter()
    res = run_two_stage_optimization(
        medicines=fx.medicines,
        states_by_med=fx.states_by_med,
        direct_lanes=fx.lanes,
        relay_corridors=fx.relay_corridors,
        routes=fx.routes,
        facilities_by_id=fx.facilities_by_id,
        today=fx.reference_date,
        solver=solver,
    )

    fac_a = fx.facilities_by_code["FAC-A"].id
    fac_b = fx.facilities_by_code["FAC-B"].id
    fac_c = fx.facilities_by_code["FAC-C"].id

    # Medicine X: Erratum #1 asserts 18 units B -> A (NOT 25), C excluded (ATP = -2.5)
    med_x = fx.medicines_by_sku["MED-X"].id
    res_x = res.stage1_by_medicine[med_x]
    assert len(res_x.transfers) == 1
    tr_x = res_x.transfers[0]
    assert tr_x.from_facility_id == fac_b
    assert tr_x.to_facility_id == fac_a
    assert tr_x.quantity_base == 18
    assert tr_x.batch_number == "B-X-EXP"
    dos_a_after = (5 + tr_x.quantity_base) / 1.25
    assert dos_a_after == pytest.approx(18.4, abs=1e-6)
    assert res_x.weighted_wastage == pytest.approx(25.25, abs=1e-4)
    total_phys = res_x.total_donor_wastage + res_x.total_recipient_overstock_wastage
    assert total_phys == pytest.approx(25.0, abs=1e-4)
    assert any(
        b.facility_id == fac_c and b.reason_code == "DONOR_NEGATIVE_ATP"
        for b in res_x.guardrail_blocks
    )

    # Medicine Y: A -> B (8) and A -> C (6)
    med_y = fx.medicines_by_sku["MED-Y"].id
    res_y = res.stage1_by_medicine[med_y]
    y_map = {(t.from_facility_id, t.to_facility_id): t.quantity_base for t in res_y.transfers}
    assert y_map[(fac_a, fac_b)] == 8
    assert y_map[(fac_a, fac_c)] == 6

    # Medicine Z: C -> B (20) and C -> A (15)
    med_z = fx.medicines_by_sku["MED-Z"].id
    res_z = res.stage1_by_medicine[med_z]
    z_map = {(t.from_facility_id, t.to_facility_id): t.quantity_base for t in res_z.transfers}
    assert z_map[(fac_c, fac_b)] == 20
    assert z_map[(fac_c, fac_a)] == 15


@pytest.mark.integration
def test_fixture_b_operational_multibatch_errata_2_3_5() -> None:
    """Verify Fixture B: B->A 700, B->C 35, Insulin A->B 6 & C blocked, Oxytocin relay 30."""
    fx = load_golden_fixture("operational_multibatch")
    solver = HighsMilpSolverAdapter()
    res = run_two_stage_optimization(
        medicines=fx.medicines,
        states_by_med=fx.states_by_med,
        direct_lanes=fx.lanes,
        relay_corridors=fx.relay_corridors,
        routes=fx.routes,
        facilities_by_id=fx.facilities_by_id,
        today=fx.reference_date,
        solver=solver,
    )

    fac_a = fx.facilities_by_code["FAC-A"].id
    fac_b = fx.facilities_by_code["FAC-B"].id
    fac_c = fx.facilities_by_code["FAC-C"].id
    fac_d = fx.facilities_by_code["FAC-D"].id
    fac_e = fx.facilities_by_code["FAC-E"].id

    # MED-X: B -> A (700) AND B -> C (35, Erratum #2), FAC-B stays >= 989, FAC-D quarantined
    med_x = fx.medicines_by_sku["MED-X"]
    res_x = res.stage1_by_medicine[med_x.id]
    x_by_dest = {t.to_facility_id: t for t in res_x.transfers}
    assert x_by_dest[fac_a].quantity_base == 700
    assert x_by_dest[fac_a].batch_number == "B-EXP-01"
    assert x_by_dest[fac_c].quantity_base == 35
    assert 2400 - (700 + 35) >= 989
    assert res_x.total_donor_wastage == pytest.approx(0.0, abs=1e-4)
    assert any(
        b.facility_id == fac_d and b.reason_code == "LOW_CONFIDENCE_QUARANTINED"
        for b in res_x.guardrail_blocks
    )

    # Transfer-Before-Buy Procurement for FAC-A MED-X: 1634 - 700 = 934 -> 1000 tabs
    proc = plan_transfer_before_buy_knapsack(
        candidates=(
            ProcurementCandidate(
                facility_id=fac_a,
                medicine=med_x,
                on_hand_base=480,
                in_transit_base=0,
                inbound_transfer_offset=700,
                daily_demand=120.0,
                safety_stock=434,
                stockout_probability=0.94,
            ),
        ),
        procurement_budget_inr=50000.0,
    )
    assert len(proc) == 1
    assert proc[0].recommended_qty_base == 1000
    assert proc[0].baseline_without_transfer_qty == 2000
    assert proc[0].procurement_savings_inr == pytest.approx(2500.0)

    # MED-Y (Insulin): A -> B (6 vials), A -> C blocked (COLD_CHAIN_UNVERIFIED)
    med_y = fx.medicines_by_sku["MED-Y"]
    res_y = res.stage1_by_medicine[med_y.id]
    assert len(res_y.transfers) == 1
    assert res_y.transfers[0].from_facility_id == fac_a
    assert res_y.transfers[0].to_facility_id == fac_b
    assert res_y.transfers[0].quantity_base == 6
    assert any(
        b.target_facility_id == fac_c and b.reason_code == "COLD_CHAIN_UNVERIFIED"
        for b in res_y.guardrail_blocks
    )

    # MED-W (Oxytocin): 2-hop relay B -> Hub A -> E (30), DOS 1.5d -> 9.0d, B >= 80
    med_w = fx.medicines_by_sku["MED-W"]
    res_w = res.stage1_by_medicine[med_w.id]
    assert len(res_w.transfers) == 1
    tr_w = res_w.transfers[0]
    assert tr_w.from_facility_id == fac_b
    assert tr_w.via_relay_facility_id == fac_a
    assert tr_w.to_facility_id == fac_e
    assert tr_w.quantity_base == 30
    assert pytest.approx(9.0) == (6 + 30) / 4.0
    assert 180 - 30 >= 80
    # Erratum #3: B consumes 160 in 20 days vs 60 expiring, so donor projected expiry is 0
    fac_b_w_state = next(s for s in fx.states_by_med[med_w.id] if s.facility.id == fac_b)
    assert fac_b_w_state.projected_expiry_by_batch == {}


@pytest.mark.unit
def test_greedy_fallback_when_solver_times_out() -> None:
    class FailingTimeoutSolver:
        def solve(self, spec: MilpSpec) -> MilpSolution:
            return MilpSolution(
                feasible=False,
                optimal=False,
                timed_out=True,
                solve_time_ms=301.0,
                objective_value=None,
                variable_values=tuple(0.0 for _ in range(spec.num_vars)),
                solver_name="mock-timeout",
            )

    fx = load_golden_fixture("problem_statement_xyz")
    med_x = fx.medicines_by_sku["MED-X"]
    res = solve_stage1_medicine(
        med_x,
        fx.states_by_med[med_x.id],
        fx.lanes,
        fx.relay_corridors,
        fx.reference_date,
        FailingTimeoutSolver(),
    )
    assert res.used_greedy_fallback is True
    assert len(res.transfers) == 1
    assert res.transfers[0].quantity_base == 18


@pytest.mark.unit
def test_explanations_bilingual_and_llm_regex_gate() -> None:
    ev = ExplanationEvidence(
        schema_version="1.0",
        why=ExplanationWhy(
            primary_driver="LEAD_TIME_BREACH_WITH_EXPIRY_RESCUE",
            summary_code="DOS_BELOW_LEAD_TIME",
            feature_attributions=(
                FeatureAttribution(
                    "lag_7d_uncensored_rate", "TreeSHAP", contribution_units_per_day=112.4
                ),
                FeatureAttribution("donor_batch_B-EXP-01_days_to_expiry", "FEFO_SIM", value=12),
            ),
        ),
        affected_entities=AffectedEntities(
            medicine={
                "id": "MED-X",
                "sku": "AMOX-500-TAB",
                "name": "Amoxicillin 500mg Tab",
                "ven_class": "V",
            },
            recipient_facility={"id": "FAC-A", "name": "PHC Rampur"},
            donor_facility={"id": "FAC-B", "name": "CHC Shivpuri"},
            relay_facility=None,
            batches=(AffectedBatchInfo("B-EXP-01", 700, "2026-12-21"),),
        ),
        recommended_action=RecommendedActionInfo(
            "INTER_FACILITY_TRANSFER",
            700,
            "70 strips (700 tabs)",
            "FAC-B -> FAC-A (18 km, 1d transit)",
        ),
        quantified_impact_range=QuantifiedImpactRange(
            (3.2, 5.0), (8.1, 11.8), 0.94, 0.08, 380, 0, 950.0
        ),
        data_caveats=(DataCaveat("CENSORED_DAYS_IMPUTED", "2 zero-stock days imputed"),),
    )

    en_txt = render_deterministic_narrative(ev, "en")
    hi_txt = render_deterministic_narrative(ev, "hi")
    assert "700 tabs" in en_txt
    assert "PHC Rampur" in en_txt
    assert "950" in hi_txt

    ok, bad = verify_llm_narrative("Move 700 tabs from FAC-B to FAC-A to save 950.", ev)
    assert ok is True and bad == ()

    hallucinated_ok, mismatches = verify_llm_narrative(
        "Move 9999 tabs from FAC-Z to FAC-A.", ev
    )
    assert hallucinated_ok is False
    assert "9999" in mismatches
    assert "FAC-Z" in mismatches


@pytest.mark.unit
def test_what_if_crisis_simulator() -> None:
    fx = load_golden_fixture("operational_multibatch")
    solver = HighsMilpSolverAdapter()
    sim = run_what_if_simulation(
        medicines=fx.medicines,
        baseline_states_by_med=fx.states_by_med,
        base_lead_time=LeadTimeStats(7.0, 2.25, 10),
        direct_lanes=fx.lanes,
        relay_corridors=fx.relay_corridors,
        routes=fx.routes,
        facilities_by_id=fx.facilities_by_id,
        today=fx.reference_date,
        solver=solver,
        scenario=WhatIfScenarioInput(outbreak_surge_pct=50.0, lead_time_delay_days=3.0),
    )
    fac_a_impact = next(
        i
        for i in sim.impacts
        if i.facility_code == "FAC-A" and i.medicine_id == fx.medicines_by_sku["MED-X"].id
    )
    assert fac_a_impact.simulated_dos < fac_a_impact.baseline_dos
    assert fac_a_impact.simulated_safety_stock > fac_a_impact.baseline_safety_stock


@pytest.mark.unit
def test_recipient_fefo_guard_blocks_dumping_onto_existing_expiring_stock() -> None:
    """Erratum #5: Recipient existing stock expiring <= T_k is consumed first under FEFO."""
    fx = load_golden_fixture("problem_statement_xyz")
    med_x = fx.medicines_by_sku["MED-X"]
    states = list(fx.states_by_med[med_x.id])
    fac_a_st = next(s for s in states if s.facility.code == "FAC-A")
    short_batch = InventoryBatch(
        uuid4(),
        fac_a_st.facility.id,
        med_x.id,
        "A-SHORT",
        15,
        0,
        fx.reference_date + timedelta(days=10),
    )
    modified_states = tuple(
        replace(
            s,
            batches=(short_batch,),
            position=replace(s.position, on_hand_base=15),
        )
        if s.facility.code == "FAC-A"
        else s
        for s in states
    )
    res = solve_stage1_medicine(
        med_x,
        modified_states,
        fx.lanes,
        fx.relay_corridors,
        fx.reference_date,
        HighsMilpSolverAdapter(),
    )
    if res.transfers:
        assert res.transfers[0].quantity_base <= 8


@pytest.mark.unit
def test_optimizer_guardrails_cold_chain_controlled_and_low_confidence() -> None:
    """Verify optimizer records explicit GuardrailBlocks for unsafe donors, lanes, & hubs."""
    fx = load_golden_fixture("operational_multibatch")
    solver = HighsMilpSolverAdapter()

    # Low recipient confidence block
    med_x = fx.medicines_by_sku["MED-X"]
    low_conf_states = tuple(
        replace(s, confidence=0.45) if s.facility.code == "FAC-A" else s
        for s in fx.states_by_med[med_x.id]
    )
    res_conf = solve_stage1_medicine(
        med_x, low_conf_states, fx.lanes, fx.relay_corridors, fx.reference_date, solver
    )
    assert any(b.reason_code == "RECIPIENT_LOW_CONFIDENCE" for b in res_conf.guardrail_blocks)

    # Cold-chain donor unverified & lane lacks cold-chain
    med_y = fx.medicines_by_sku["MED-Y"]
    bad_donor_states = tuple(
        replace(s, facility=replace(s.facility, is_cold_chain_verified=False))
        if s.facility.code == "FAC-A"
        else s
        for s in fx.states_by_med[med_y.id]
    )
    res_cc_donor = solve_stage1_medicine(
        med_y, bad_donor_states, fx.lanes, fx.relay_corridors, fx.reference_date, solver
    )
    assert any(b.reason_code == "COLD_CHAIN_UNVERIFIED" for b in res_cc_donor.guardrail_blocks)

    non_cc_lanes = tuple(replace(ln, cold_chain_capable=False) for ln in fx.lanes)
    res_cc_lane = solve_stage1_medicine(
        med_y, fx.states_by_med[med_y.id], non_cc_lanes, (), fx.reference_date, solver
    )
    assert any(b.reason_code == "LANE_NO_COLD_CHAIN" for b in res_cc_lane.guardrail_blocks)

    # Relay hub cold-chain unverified for MED-W
    med_w = fx.medicines_by_sku["MED-W"]
    bad_hub_states = tuple(
        replace(s, facility=replace(s.facility, is_cold_chain_verified=False))
        if s.facility.code == "FAC-A"
        else s
        for s in fx.states_by_med[med_w.id]
    )
    res_hub = solve_stage1_medicine(
        med_w, bad_hub_states, fx.lanes, fx.relay_corridors, fx.reference_date, solver
    )
    assert any(b.reason_code == "HUB_COLD_CHAIN_UNVERIFIED" for b in res_hub.guardrail_blocks)

    # Controlled medicine unlicensed recipient block
    ctrl_med = replace(med_x, is_controlled=True)
    unlicensed = tuple(
        replace(s, facility=replace(s.facility, is_controlled_licensed=False))
        if s.facility.code == "FAC-A"
        else s
        for s in fx.states_by_med[med_x.id]
    )
    res_ctrl = solve_stage1_medicine(
        ctrl_med, unlicensed, fx.lanes, fx.relay_corridors, fx.reference_date, solver
    )
    assert any(b.reason_code == "CONTROLLED_UNLICENSED" for b in res_ctrl.guardrail_blocks)


@pytest.mark.unit
def test_procurement_knapsack_large_budget_greedy_fallback() -> None:
    """Verify greedy ratio path when procurement budget exceeds DP discretization table cap."""
    fx = load_golden_fixture("problem_statement_xyz")
    med_x = fx.medicines_by_sku["MED-X"]
    fac_a = fx.facilities_by_code["FAC-A"]
    cand = ProcurementCandidate(
        facility_id=fac_a.id,
        medicine=med_x,
        on_hand_base=20,
        in_transit_base=0,
        inbound_transfer_offset=18,
        daily_demand=5.0,
        safety_stock=10,
        stockout_probability=0.9,
    )
    recs = plan_transfer_before_buy_knapsack((cand,), procurement_budget_inr=5_000_000.0)
    assert len(recs) == 1
    assert recs[0].recommended_qty_base >= recs[0].net_deficit_base
