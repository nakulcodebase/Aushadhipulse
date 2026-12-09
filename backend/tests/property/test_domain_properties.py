"""Hypothesis property tests for Milestone 1 domain invariants."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from app.domain.expiry import simulate_fefo_expiry
from app.domain.imputation import DailyDispenseObservation, impute_censored_demand
from app.domain.ledger import (
    InventoryBatch,
    LedgerEvent,
    MovementType,
    StockPosition,
    apply_ledger_event,
)
from hypothesis import given, settings
from hypothesis import strategies as st


@pytest.mark.property
@given(
    initial_stock=st.integers(min_value=0, max_value=2000),
    deltas=st.lists(
        st.tuples(
            st.sampled_from([MovementType.RECEIPT, MovementType.DISPENSE, MovementType.ADJUSTMENT]),
            st.integers(min_value=1, max_value=300),
        ),
        min_size=1,
        max_size=25,
    ),
)
@settings(max_examples=100)
def test_ledger_conserves_stock_and_monotonic_version(
    initial_stock: int, deltas: list[tuple[MovementType, int]]
) -> None:
    """Property: stock_version strictly increments and on_hand is never negative."""
    fac_id, med_id, batch_id = uuid4(), uuid4(), uuid4()
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    pos = StockPosition(fac_id, med_id, 0, initial_stock, 0, 0, 0, t0)
    batch = InventoryBatch(batch_id, fac_id, med_id, "LOT-1", initial_stock, 0, date(2027, 6, 1))
    batches: tuple[InventoryBatch, ...] = (batch,)

    expected_unclamped = initial_stock
    any_collision = False
    for idx, (mtype, qty) in enumerate(deltas):
        signed_qty = qty if mtype == MovementType.RECEIPT else -qty
        expected_unclamped += signed_qty
        if expected_unclamped < 0:
            any_collision = True
        ev = LedgerEvent(
            id=uuid4(),
            facility_id=fac_id,
            medicine_id=med_id,
            batch_id=batch_id,
            movement_type=mtype,
            quantity_delta_base=signed_qty,
            reference_id=f"REF-{idx}",
            idempotency_key=f"KEY-{idx}",
            client_occurred_at=t0 + timedelta(minutes=idx),
            server_recorded_at=t0 + timedelta(minutes=idx + 1),
        )
        pos, batches, _ = apply_ledger_event(pos, batches, ev)
        assert pos.stock_version == idx + 1
        assert pos.on_hand_base >= 0
        assert batches[0].on_hand_base >= 0

    if not any_collision:
        assert pos.on_hand_base == expected_unclamped
        assert pos.has_negative_collision is False


@pytest.mark.property
@given(
    prefix_vals=st.lists(st.floats(min_value=1.0, max_value=100.0), min_size=5, max_size=20),
    suffix_vals=st.lists(st.floats(min_value=1.0, max_value=1000.0), min_size=1, max_size=10),
)
@settings(max_examples=50)
def test_causal_imputation_ignores_future(
    prefix_vals: list[float], suffix_vals: list[float]
) -> None:
    """Property: changing observations after t never alters imputed value at t (Erratum #8)."""
    prefix = [DailyDispenseObservation(v, 50.0, 8.0) for v in prefix_vals]
    censored = DailyDispenseObservation(0.0, 0.0, 8.0)
    obs1 = tuple(
        prefix + [censored] + [DailyDispenseObservation(1.0, 50.0, 8.0) for _ in suffix_vals]
    )
    obs2 = tuple(
        prefix + [censored] + [DailyDispenseObservation(v, 50.0, 8.0) for v in suffix_vals]
    )
    res1 = impute_censored_demand(obs1)
    res2 = impute_censored_demand(obs2)
    t_idx = len(prefix)
    assert res1.corrected_daily[t_idx] == pytest.approx(res2.corrected_daily[t_idx], rel=1e-9)


@pytest.mark.property
@given(
    qty_a=st.integers(min_value=10, max_value=500),
    qty_b=st.integers(min_value=10, max_value=500),
    daily_demand=st.floats(min_value=0.0, max_value=60.0),
)
@settings(max_examples=60)
def test_fefo_conserves_total_batch_units(
    qty_a: int, qty_b: int, daily_demand: float
) -> None:
    """Property: dispensed + expired never exceeds initial unreserved batch quantity."""
    fac_id, med_id = uuid4(), uuid4()
    today = date(2026, 12, 9)
    batches = (
        InventoryBatch(uuid4(), fac_id, med_id, "LOT-A", qty_a, 0, today + timedelta(days=5)),
        InventoryBatch(uuid4(), fac_id, med_id, "LOT-B", qty_b, 0, today + timedelta(days=10)),
    )
    summary = simulate_fefo_expiry(fac_id, med_id, batches, daily_demand, today, 14, 2.0)
    for proj in summary.batch_projections:
        total_out = proj.projected_dispensed_base + proj.projected_expired_base
        assert total_out <= proj.initial_unreserved_base + 1e-6
