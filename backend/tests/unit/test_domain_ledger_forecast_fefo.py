"""Unit tests for Milestone 1 domain core: master data, lead time, ledger, forecasting, FEFO."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import numpy as np
import pytest
from app.adapters.ml.lgbm_forecaster import LightGbmQuantileAdapter
from app.domain.expiry import ExpiryDirective, simulate_fefo_expiry
from app.domain.forecasting import (
    DemandQuadrant,
    classify_syntetos_boylan,
    evaluate_drift_metrics,
    forecast_sba,
    forecast_tsb,
    generate_forecast,
)
from app.domain.imputation import DailyDispenseObservation, impute_censored_demand
from app.domain.lead_time import (
    PurchaseOrderHistory,
    compute_safety_stock,
    estimate_lead_time_stats,
)
from app.domain.ledger import (
    InventoryBatch,
    LedgerEvent,
    MovementType,
    StockPosition,
    apply_ledger_event,
    release_batch_reservation,
    reserve_batch_stock,
)
from app.domain.master_data import (
    AwareClass,
    Medicine,
    VenClass,
    resolve_medicine_by_term,
)
from app.domain.staleness import assess_staleness, compute_effective_stock


@pytest.mark.unit
def test_master_data_ven_and_uom() -> None:
    med = Medicine(
        id=uuid4(),
        sku="AMOX-500-TAB",
        name="Amoxicillin 500mg Tab",
        inn_group="Amoxicillin",
        synonyms=("Amoxil", "Amoxycillin 500"),
        base_unit="tab",
        units_per_pack=10,
        pack_label="strips",
        ven_class=VenClass.V,
        aware_class=AwareClass.ACCESS,
        requires_cold_chain=False,
        is_controlled=False,
        min_shelf_life_days=30,
        unit_cost=2.5,
        moq_base_units=500,
    )
    assert med.horizon_days == 14
    assert med.ven_class.approval_ttl_hours == 4
    assert med.packs_to_base(70) == 700
    assert med.format_quantity(700) == "70 strips (700 tab)"
    assert resolve_medicine_by_term((med,), "amoxil") == med
    assert resolve_medicine_by_term((med,), "unknown") is None


@pytest.mark.unit
def test_lead_time_normal_and_gamma_skew_fallback() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    low_skew = (
        PurchaseOrderHistory("SUP-1", "MP", now - timedelta(days=7), now),
        PurchaseOrderHistory("SUP-1", "MP", now - timedelta(days=8), now),
    )
    stats_low = estimate_lead_time_stats(low_skew)
    assert stats_low.coefficient_of_variation < 0.5
    ss_norm = compute_safety_stock(120.0, 20.0, stats_low, VenClass.V)
    assert ss_norm > 0

    high_skew = (
        PurchaseOrderHistory("SUP-1", "MP", now - timedelta(days=2), now),
        PurchaseOrderHistory("SUP-1", "MP", now - timedelta(days=20), now),
        PurchaseOrderHistory("SUP-1", "MP", now - timedelta(days=3), now),
    )
    stats_high = estimate_lead_time_stats(high_skew)
    assert stats_high.coefficient_of_variation > 0.5
    ss_gamma = compute_safety_stock(10.0, 4.0, stats_high, VenClass.V)
    assert ss_gamma > 0


@pytest.mark.unit
def test_ledger_monotonic_version_and_negative_collision_quarantine() -> None:
    fac_id, med_id, batch_id = uuid4(), uuid4(), uuid4()
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    pos = StockPosition(
        fac_id,
        med_id,
        stock_version=1,
        on_hand_base=50,
        reserved_base=0,
        in_transit_base=20,
        quarantined_base=0,
        last_count_at=t0,
    )
    batch = InventoryBatch(
        batch_id,
        fac_id,
        med_id,
        "B-01",
        on_hand_base=50,
        reserved_base=0,
        expiry_date=date(2027, 1, 1),
    )

    pos, (batch,) = reserve_batch_stock(pos, (batch,), batch_id, 10)
    assert pos.stock_version == 2
    assert pos.reserved_base == 10
    assert batch.unreserved_base == 40

    pos, (batch,) = release_batch_reservation(pos, (batch,), batch_id, 10)
    assert pos.stock_version == 3
    assert pos.reserved_base == 0

    # Offline collision: dispensing 70 from 50 clamps to 0 and freezes outbound
    ev = LedgerEvent(
        id=uuid4(),
        facility_id=fac_id,
        medicine_id=med_id,
        batch_id=batch_id,
        movement_type=MovementType.DISPENSE,
        quantity_delta_base=-70,
        reference_id="OFFLINE-SYNC-1",
        idempotency_key="idem-1",
        client_occurred_at=t0,
        server_recorded_at=t0 + timedelta(minutes=5),
    )
    pos2, (batch2,), rec = apply_ledger_event(pos, (batch,), ev)
    assert pos2.on_hand_base == 0
    assert pos2.stock_version == 4
    assert pos2.outbound_frozen is True
    assert pos2.has_negative_collision is True
    assert rec.is_negative_collision is True
    assert batch2.on_hand_base == 0

    # Transfer in reduces in_transit
    ev_in = LedgerEvent(
        id=uuid4(),
        facility_id=fac_id,
        medicine_id=med_id,
        batch_id=batch_id,
        movement_type=MovementType.TRANSFER_IN,
        quantity_delta_base=20,
        reference_id="TRF-1",
        idempotency_key="idem-2",
        client_occurred_at=t0,
        server_recorded_at=t0 + timedelta(minutes=10),
    )
    pos3, _, _ = apply_ledger_event(pos2, (batch2,), ev_in)
    assert pos3.on_hand_base == 20
    assert pos3.in_transit_base == 0


@pytest.mark.unit
def test_staleness_quarantine_thresholds() -> None:
    now = datetime(2026, 12, 10, tzinfo=UTC)
    assert compute_effective_stock(100, 20, 35.0) == 85.0
    stale = assess_staleness(
        last_count_base=100,
        receipts_since_count_base=0,
        estimated_demand_since_count=20.0,
        last_count_at=now - timedelta(days=5),
        now=now,
        uncensored_history_days=5,
        has_negative_collision=False,
        confidence_override=0.52,
    )
    assert stale.outbound_frozen is True
    assert stale.recommended_action == "VERIFY_STOCK_FIRST"


@pytest.mark.unit
def test_causal_imputation_no_lookahead_leakage() -> None:
    # Day 15 is zero-stock; changing day 16..20 MUST NOT affect imputed day 15 (Erratum #8)
    base_obs = [DailyDispenseObservation(10.0, 50.0, 8.0) for _ in range(15)]
    base_obs.append(DailyDispenseObservation(0.0, 0.0, 8.0))  # idx 15 censored
    obs_a = tuple(base_obs + [DailyDispenseObservation(10.0, 40.0, 8.0) for _ in range(5)])
    obs_b = tuple(base_obs + [DailyDispenseObservation(999.0, 40.0, 8.0) for _ in range(5)])

    res_a = impute_censored_demand(obs_a)
    res_b = impute_censored_demand(obs_b)
    assert res_a.imputed_indices == (15,)
    assert res_a.corrected_daily[15] == pytest.approx(res_b.corrected_daily[15], rel=1e-9)
    assert res_a.corrected_daily[15] == pytest.approx(10.0, rel=1e-6)


@pytest.mark.unit
def test_sba_tsb_cold_start_and_lightgbm_treeshap() -> None:
    intermittent = np.array([0, 0, 5, 0, 0, 5, 0, 0, 6, 0, 0, 5, 0, 0, 5, 0, 0, 5], dtype=float)
    q_int, adi, cv2 = classify_syntetos_boylan(intermittent)
    assert q_int is DemandQuadrant.INTERMITTENT
    assert adi >= 1.32 and cv2 < 0.49
    rate_sba, _, _ = forecast_sba(intermittent)
    assert rate_sba > 0.0

    lumpy = np.array([0, 0, 2, 0, 0, 40, 0, 0, 1, 0, 0, 55, 0, 0, 3, 0, 0, 60], dtype=float)
    q_lumpy, _, _ = classify_syntetos_boylan(lumpy)
    assert q_lumpy is DemandQuadrant.LUMPY
    rate_tsb, _, _ = forecast_tsb(lumpy)
    assert rate_tsb > 0.0

    # Cold start (< 14 uncensored days)
    cold_obs = tuple(DailyDispenseObservation(40.0, 100.0, 8.0) for _ in range(5))
    cold_fc = generate_forecast(
        cold_obs,
        horizon_days=14,
        available_stock_base=100.0,
        catchment_pop=15000,
        tier_peer_rate_per_1k=3.0,
        ven_weight=3.0,
        is_cold_chain=False,
    )
    assert cold_fc.quadrant is DemandQuadrant.COLD_START
    assert "COLD_START_PRIOR" in cold_fc.caveats

    # Smooth series with LightGBM adapter + TreeSHAP
    smooth_obs = tuple(DailyDispenseObservation(120.0 + (i % 3), 500.0, 8.0) for i in range(21))
    adapter = LightGbmQuantileAdapter()
    fc = generate_forecast(
        smooth_obs,
        horizon_days=14,
        available_stock_base=480.0,
        catchment_pop=25000,
        tier_peer_rate_per_1k=4.5,
        ven_weight=3.0,
        is_cold_chain=False,
        quantile_forecaster=adapter,
    )
    assert fc.quadrant is DemandQuadrant.SMOOTH
    assert fc.algorithm == "LIGHTGBM_QUANTILE"
    assert "lag_7d_uncensored_rate" in fc.attributions
    assert fc.horizon_p10 <= fc.horizon_p50 <= fc.horizon_p90


@pytest.mark.unit
def test_fefo_wastage_matches_fixture_b_amoxicillin() -> None:
    fac_id, med_id = uuid4(), uuid4()
    today = date(2026, 12, 9)
    # Fixture B FAC-B MED-X: B-EXP-01 (1100 exp 12d), B-STD-02 (1300 exp 180d) -> 380 / ₹950
    batches = (
        InventoryBatch(uuid4(), fac_id, med_id, "B-EXP-01", 1100, 0, today + timedelta(days=12)),
        InventoryBatch(uuid4(), fac_id, med_id, "B-STD-02", 1300, 0, today + timedelta(days=180)),
    )
    summary = simulate_fefo_expiry(
        fac_id, med_id, batches, daily_demand=60.0, today=today, horizon_days=14, unit_cost=2.5
    )
    assert summary.total_projected_expired_base == pytest.approx(380.0)
    assert summary.total_wastage_value_inr == pytest.approx(950.0)
    assert summary.batch_projections[0].directive is ExpiryDirective.RESCUE_TRANSFER


@pytest.mark.unit
def test_drift_metrics_alert() -> None:
    realized = np.array([100.0, 120.0, 110.0, 130.0])
    bad_pred = np.array([140.0, 160.0, 150.0, 170.0])
    drift = evaluate_drift_metrics(realized, bad_pred, baseline_wape=0.10)
    assert drift.drift_alert is True
    assert drift.reason is not None


@pytest.mark.unit
def test_partial_day_imputation_erratic_sba_tsb_generate_forecast() -> None:
    # Partial-day stockout scaling + full zero-stock imputation in generate_forecast
    obs_partial = tuple(
        [DailyDispenseObservation(10.0, 50.0, 8.0) for _ in range(16)]
        + [DailyDispenseObservation(4.0, 10.0, 4.0)]  # half day -> scaled to 8.0
        + [DailyDispenseObservation(0.0, 0.0, 8.0)]  # full stockout -> imputed
    )
    imp = impute_censored_demand(obs_partial)
    assert 16 in imp.partial_scaled_indices
    assert 17 in imp.imputed_indices

    # Erratic via generate_forecast with LightGBM conformal widening
    adapter = LightGbmQuantileAdapter()
    erratic_obs = tuple(
        DailyDispenseObservation(5.0 if i % 2 == 0 else 80.0, 200.0, 8.0) for i in range(20)
    )
    fc_err = generate_forecast(
        erratic_obs,
        horizon_days=7,
        available_stock_base=50.0,
        catchment_pop=10000,
        tier_peer_rate_per_1k=3.0,
        ven_weight=2.0,
        is_cold_chain=True,
        quantile_forecaster=adapter,
    )
    assert fc_err.quadrant is DemandQuadrant.ERRATIC
    assert fc_err.algorithm == "LIGHTGBM_CONFORMAL"

    # Intermittent via generate_forecast
    int_obs = tuple(
        DailyDispenseObservation(6.0 if i % 3 == 0 else 0.0, 100.0, 8.0) for i in range(45)
    )
    fc_int = generate_forecast(
        int_obs,
        horizon_days=14,
        available_stock_base=10.0,
        catchment_pop=10000,
        tier_peer_rate_per_1k=1.0,
        ven_weight=1.0,
        is_cold_chain=False,
    )
    assert fc_int.quadrant is DemandQuadrant.INTERMITTENT
    assert fc_int.algorithm == "SBA"

    # Lumpy via generate_forecast
    lumpy_obs = tuple(
        DailyDispenseObservation((5.0 if i % 6 == 0 else 45.0) if i % 3 == 0 else 0.0, 100.0, 8.0)
        for i in range(45)
    )
    fc_lumpy = generate_forecast(
        lumpy_obs,
        horizon_days=14,
        available_stock_base=10.0,
        catchment_pop=10000,
        tier_peer_rate_per_1k=1.0,
        ven_weight=2.0,
        is_cold_chain=False,
    )
    assert fc_lumpy.quadrant is DemandQuadrant.LUMPY
    assert fc_lumpy.algorithm == "TSB"

    # Staleness auto-confidence path (without override)
    now = datetime(2026, 12, 10, tzinfo=UTC)
    auto_stale = assess_staleness(
        last_count_base=50,
        receipts_since_count_base=0,
        estimated_demand_since_count=10.0,
        last_count_at=now - timedelta(days=12),
        now=now,
        uncensored_history_days=10,
        has_negative_collision=False,
    )
    assert auto_stale.outbound_frozen is True
    assert auto_stale.confidence < 0.60


@pytest.mark.unit
def test_runtime_ports_and_forecast_edge_cases() -> None:
    from app.adapters.runtime import FixedClock, NumpySeededRng
    from app.domain.ports.channels import VerifiedChannelMessage
    from app.domain.ports.clock import Clock
    from app.domain.ports.rng import RngPort
    from app.domain.ports.solver import LinearConstraint, MilpSolution, MilpSpec

    t0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    clock: Clock = FixedClock(t0)
    rng: RngPort = NumpySeededRng(7)
    assert clock.now() == t0
    assert clock.today() == date(2026, 12, 9)
    assert rng.normal(0.0, 1.0) is not None

    msg = VerifiedChannelMessage(
        channel="SMS",
        carrier_sender_id="CARRIER-1",
        device_signature="sig-hex",
        facility_code="FAC-A",
        medicine_sku="AMOX-500-TAB",
        quantity_base=100,
        occurred_at=t0,
    )
    assert msg.channel == "SMS"
    spec = MilpSpec(1, (1.0,), (0.0,), (10.0,), (0,), (LinearConstraint((0,), (1.0,), 0.0, 5.0),))
    sol = MilpSolution(True, True, False, 1.2, 0.0, (0.0,), "test")
    assert spec.num_vars == 1 and sol.feasible

    # Edge cases: empty series and all-zero series
    q_empty, _, _ = classify_syntetos_boylan(np.array([], dtype=float))
    assert q_empty is DemandQuadrant.COLD_START
    q_zero, _, _ = classify_syntetos_boylan(np.zeros(20, dtype=float))
    assert q_zero is DemandQuadrant.INTERMITTENT
    assert forecast_sba(np.zeros(10, dtype=float))[0] == 0.0
    assert forecast_tsb(np.zeros(10, dtype=float))[0] == 0.0
    assert forecast_tsb(np.array([], dtype=float))[0] == 0.0
