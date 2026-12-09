"""Stateless counterfactual What-If crisis simulator (R8)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from app.domain.lead_time import LeadTimeStats, compute_safety_stock
from app.domain.master_data import Facility, Medicine
from app.domain.optimizer import (
    FacilityMedicineState,
    RelayCorridor,
    TransportLane,
    TwoStageOptimizationResult,
    VehicleRouteSpec,
    run_two_stage_optimization,
)
from app.domain.ports.solver import SolverPort


@dataclass(frozen=True)
class WhatIfScenarioInput:
    """Interactive counterfactual stress-test parameters."""

    outbreak_surge_pct: float = 0.0  # e.g. +50.0 for +50%
    lead_time_delay_days: float = 0.0  # e.g. +3.0 days


@dataclass(frozen=True)
class WhatIfFacilityImpact:
    """Per-facility before vs. counterfactual DOS and safety stock delta."""

    facility_id: UUID
    facility_code: str
    medicine_id: UUID
    baseline_dos: float
    simulated_dos: float
    baseline_safety_stock: int
    simulated_safety_stock: int
    baseline_daily_demand: float
    simulated_daily_demand: float


@dataclass(frozen=True)
class WhatIfSimulationResult:
    """Output of stateless counterfactual What-If run."""

    scenario: WhatIfScenarioInput
    impacts: tuple[WhatIfFacilityImpact, ...]
    optimization: TwoStageOptimizationResult


def run_what_if_simulation(
    medicines: tuple[Medicine, ...],
    baseline_states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]],
    base_lead_time: LeadTimeStats,
    direct_lanes: tuple[TransportLane, ...],
    relay_corridors: tuple[RelayCorridor, ...],
    routes: tuple[VehicleRouteSpec, ...],
    facilities_by_id: dict[UUID, Facility],
    today: date,
    solver: SolverPort,
    scenario: WhatIfScenarioInput,
) -> WhatIfSimulationResult:
    """Evaluate outbreak surge and lead-time delay over cached baseline states."""
    surge_mult = max(0.2, 1.0 + scenario.outbreak_surge_pct / 100.0)
    delayed_lt = LeadTimeStats(
        mean_days=max(0.5, base_lead_time.mean_days + scenario.lead_time_delay_days),
        variance_days=base_lead_time.variance_days,
        sample_count=base_lead_time.sample_count,
    )

    sim_states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]] = {}
    impacts: list[WhatIfFacilityImpact] = []

    for med in medicines:
        base_states = baseline_states_by_med.get(med.id, ())
        updated: list[FacilityMedicineState] = []
        for st in base_states:
            sim_demand = round(st.daily_demand * surge_mult, 3)
            sim_ss = max(
                st.safety_stock,
                compute_safety_stock(
                    sim_demand,
                    max(0.5, sim_demand * 0.2),
                    delayed_lt,
                    med.ven_class,
                ),
            )
            base_dos = st.position.on_hand_base / max(0.05, st.daily_demand)
            sim_dos = st.position.on_hand_base / max(0.05, sim_demand)
            impacts.append(
                WhatIfFacilityImpact(
                    facility_id=st.facility.id,
                    facility_code=st.facility.code,
                    medicine_id=med.id,
                    baseline_dos=round(base_dos, 2),
                    simulated_dos=round(sim_dos, 2),
                    baseline_safety_stock=st.safety_stock,
                    simulated_safety_stock=sim_ss,
                    baseline_daily_demand=st.daily_demand,
                    simulated_daily_demand=sim_demand,
                )
            )
            updated.append(
                replace(
                    st,
                    daily_demand=sim_demand,
                    safety_stock=sim_ss,
                )
            )
        sim_states_by_med[med.id] = tuple(updated)

    opt = run_two_stage_optimization(
        medicines=medicines,
        states_by_med=sim_states_by_med,
        direct_lanes=direct_lanes,
        relay_corridors=relay_corridors,
        routes=routes,
        facilities_by_id=facilities_by_id,
        today=today,
        solver=solver,
    )
    return WhatIfSimulationResult(scenario=scenario, impacts=tuple(impacts), optimization=opt)
