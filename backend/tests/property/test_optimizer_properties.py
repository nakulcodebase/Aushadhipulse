"""Hypothesis property tests for optimizer safety invariants (donor SS, conservation)."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import AwareClass, Facility, FacilityTier, Medicine, VenClass
from app.domain.optimizer import FacilityMedicineState, TransportLane, solve_stage1_medicine
from hypothesis import given, settings
from hypothesis import strategies as st


@pytest.mark.property
@given(
    donor_stock=st.integers(min_value=50, max_value=500),
    donor_demand=st.floats(min_value=1.0, max_value=10.0),
    donor_ss=st.integers(min_value=5, max_value=40),
    rec_stock=st.integers(min_value=0, max_value=30),
    rec_demand=st.floats(min_value=2.0, max_value=15.0),
)
@settings(max_examples=35, deadline=None)
def test_donor_never_below_safety_stock_plus_horizon_demand(
    donor_stock: int,
    donor_demand: float,
    donor_ss: int,
    rec_stock: int,
    rec_demand: float,
) -> None:
    """Property: Donor post-transfer stock never drops below safety_stock + 14d demand."""
    today = date(2026, 12, 9)
    med = Medicine(
        uuid4(), "TEST-MED", "Test Med", "Test", (), "tabs", 1, "tabs",
        VenClass.V, AwareClass.ACCESS, False, False, 30, 2.0, 10,
    )
    fac_d = Facility(
        uuid4(), "FAC-D", "Donor", FacilityTier.CHC, "R1", True, True, True, 20000, 10000.0, 5000.0
    )
    fac_r = Facility(
        uuid4(),
        "FAC-R",
        "Recipient",
        FacilityTier.PHC,
        "R1",
        True,
        True,
        True,
        10000,
        10000.0,
        5000.0,
    )

    b_d = InventoryBatch(
        uuid4(), fac_d.id, med.id, "B-D", donor_stock, 0, today + timedelta(days=90)
    )
    b_r = InventoryBatch(
        uuid4(), fac_r.id, med.id, "B-R", rec_stock, 0, today + timedelta(days=90)
    )

    st_d = FacilityMedicineState(
        fac_d,
        StockPosition(fac_d.id, med.id, 1, donor_stock, 0, 0, 0, None),
        (b_d,),
        donor_demand,
        donor_ss,
        0.95,
    )
    st_r = FacilityMedicineState(
        fac_r,
        StockPosition(fac_r.id, med.id, 1, rec_stock, 0, 0, 0, None),
        (b_r,),
        rec_demand,
        10,
        0.95,
    )
    lane = TransportLane(uuid4(), fac_d.id, fac_r.id, 15.0, 1, 5.0, 0.05, 1000)
    res = solve_stage1_medicine(med, (st_d, st_r), (lane,), (), today, HighsMilpSolverAdapter())

    transferred = sum(t.quantity_base for t in res.transfers)
    assert transferred <= donor_stock
    if transferred > 0:
        required_reserve = donor_demand * med.horizon_days + donor_ss
        assert donor_stock - transferred >= required_reserve - 1e-6
