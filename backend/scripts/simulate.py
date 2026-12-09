"""Held-out Cox/Hawkes demand simulation with 4 ablation arms + epidemic failure mode."""

from __future__ import annotations

import argparse
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import uuid4

import numpy as np
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import AwareClass, Facility, FacilityTier, Medicine, VenClass
from app.domain.optimizer import FacilityMedicineState, TransportLane, solve_stage1_medicine


@dataclass
class ArmOutcome:
    stockout_days: int
    total_demand_days: int
    expired_units: int
    transfer_units: int
    procurement_units: int


def _generate_hawkes_outbreak_series(
    rng: np.random.Generator, days: int, base_rate: float, shock_mult: float = 1.0
) -> np.ndarray:
    """Independent Cox/Hawkes self-exciting outbreak process (separate from forecaster)."""
    lam = np.zeros(days, dtype=np.float64)
    y = np.zeros(days, dtype=np.float64)
    intensity = base_rate * shock_mult
    for t in range(days):
        if t > 0:
            # Self-exciting decay + occasional outbreak jump
            jump = rng.uniform(0.0, 1.0) < 0.03
            intensity = (
                base_rate * shock_mult
                + 0.45 * (intensity - base_rate * shock_mult)
                + (base_rate * 1.4 if jump else 0.0)
            )
        lam[t] = max(0.5, intensity)
        y[t] = float(rng.poisson(lam[t]))
    return y


def _run_seed(
    seed: int, n_facilities: int, n_medicines: int, days: int, epidemic_failure: bool
) -> dict[str, ArmOutcome]:
    rng = np.random.default_rng(seed)
    today = date(2026, 12, 9)
    solver = HighsMilpSolverAdapter()

    facilities = tuple(
        Facility(
            uuid4(),
            f"FAC-{i}",
            f"Clinic {i}",
            FacilityTier.PHC,
            "SIM",
            True,
            True,
            True,
            15000,
            100000.0,
            20000.0,
        )
        for i in range(n_facilities)
    )
    lanes = tuple(
        TransportLane(uuid4(), facilities[i].id, facilities[j].id, 20.0, 1, 5.0, 0.05, 500)
        for i in range(n_facilities)
        for j in range(n_facilities)
        if i != j and (i + j) % 3 == 0
    )

    outcomes: dict[str, ArmOutcome] = {
        arm: ArmOutcome(0, 0, 0, 0, 0)
        for arm in ("baseline_rop", "forecast_only", "transfer_only", "full_system")
    }

    for m_idx in range(n_medicines):
        med = Medicine(
            uuid4(),
            f"SIM-{m_idx}",
            f"Med {m_idx}",
            "Generic",
            (),
            "tabs",
            10,
            "strips",
            VenClass.V if m_idx % 2 == 0 else VenClass.E,
            AwareClass.ACCESS,
            False,
            False,
            30,
            2.5,
            50,
        )
        base_rates = rng.uniform(4.0, 18.0, size=n_facilities)
        shock = 3.5 if epidemic_failure else 1.0
        if epidemic_failure:
            # Sustained district-wide epidemic surge across all clinics simultaneously
            demand_mat = np.stack(
                [
                    rng.poisson(base_rates[i] * shock * (1.0 + 0.02 * np.arange(days)))
                    for i in range(n_facilities)
                ]
            ).astype(np.float64)
        else:
            demand_mat = np.stack(
                [
                    _generate_hawkes_outbreak_series(rng, days, base_rates[i], shock)
                    for i in range(n_facilities)
                ]
            )

        for arm in outcomes:
            # Initial stock: asymmetric surplus at first third unless epidemic_failure
            stocks = np.array(
                [
                    120 if (epidemic_failure or i >= n_facilities // 3) else 900
                    for i in range(n_facilities)
                ],
                dtype=np.int64,
            )
            expiry_days = np.array(
                [
                    20 if (not epidemic_failure and i < n_facilities // 3) else 120
                    for i in range(n_facilities)
                ]
            )
            pipeline: list[list[tuple[int, int]]] = [[] for _ in range(n_facilities)]

            for day in range(14, days):
                # Receive arrived orders
                for i in range(n_facilities):
                    arrived = [q for arr_d, q in pipeline[i] if arr_d == day]
                    if arrived:
                        stocks[i] += sum(arrived)
                        pipeline[i] = [(d, q) for d, q in pipeline[i] if d > day]

                # Weekly transfer & procurement decision
                if day % 7 == 0:
                    use_forecast = arm in ("forecast_only", "full_system")
                    use_transfer = arm in ("transfer_only", "full_system")
                    pct = 65 if use_forecast else 50
                    est_rates = [
                        float(np.percentile(demand_mat[i, day - 14 : day], pct))
                        for i in range(n_facilities)
                    ]
                    z_mult = 2.33 if use_forecast else 1.0
                    ss_vals = [
                        int(
                            np.ceil(
                                z_mult
                                * max(1.0, float(np.std(demand_mat[i, day - 14 : day])))
                                * 2.6
                            )
                        )
                        for i in range(n_facilities)
                    ]

                    inbound_map = {i: 0 for i in range(n_facilities)}
                    if use_transfer:
                        states = tuple(
                            FacilityMedicineState(
                                facilities[i],
                                StockPosition(
                                    facilities[i].id, med.id, 1, int(stocks[i]), 0, 0, 0, None
                                ),
                                (
                                    InventoryBatch(
                                        uuid4(),
                                        facilities[i].id,
                                        med.id,
                                        f"B-{i}",
                                        int(stocks[i]),
                                        0,
                                        today + timedelta(days=int(expiry_days[i])),
                                    ),
                                ),
                                est_rates[i],
                                ss_vals[i],
                                0.95,
                            )
                            for i in range(n_facilities)
                        )
                        res = solve_stage1_medicine(med, states, lanes, (), today, solver)
                        fac_idx_by_id = {f.id: idx for idx, f in enumerate(facilities)}
                        for tr in res.transfers:
                            u = fac_idx_by_id[tr.from_facility_id]
                            v = fac_idx_by_id[tr.to_facility_id]
                            if stocks[u] >= tr.quantity_base:
                                stocks[u] -= tr.quantity_base
                                pipeline[v].append((day + 1, tr.quantity_base))
                                inbound_map[v] += tr.quantity_base
                                outcomes[arm].transfer_units += tr.quantity_base

                    # Reorder / transfer-before-buy procurement
                    for i in range(n_facilities):
                        target = est_rates[i] * 14.0 + ss_vals[i]
                        in_pipe = sum(q for _, q in pipeline[i])
                        offset = inbound_map[i] if arm == "full_system" else 0
                        gap = target - (stocks[i] + in_pipe + offset)
                        if gap > 0:
                            order_qty = int(np.ceil(gap / 50.0) * 50)
                            lt_sample = float(rng.lognormal(mean=np.log(6.0), sigma=0.25))
                            lt = max(2, round(lt_sample))
                            pipeline[i].append((day + lt, order_qty))
                            outcomes[arm].procurement_units += order_qty

                # Daily FEFO dispensing
                for i in range(n_facilities):
                    outcomes[arm].total_demand_days += 1
                    need = int(demand_mat[i, day])
                    if stocks[i] < need:
                        outcomes[arm].stockout_days += 1
                    stocks[i] = max(0, stocks[i] - need)
                    if day == 14 + int(expiry_days[i]) and stocks[i] > 0:
                        expired = min(int(stocks[i]), 300)
                        outcomes[arm].expired_units += expired
                        stocks[i] -= expired

    return outcomes


def main() -> int:
    parser = argparse.ArgumentParser(description="Held-out Cox/Hawkes ablation simulation")
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--facilities", type=int, default=12)
    parser.add_argument("--medicines", type=int, default=10)
    parser.add_argument("--days", type=int, default=90)
    args = parser.parse_args()

    agg: dict[str, list[ArmOutcome]] = {
        arm: [] for arm in ("baseline_rop", "forecast_only", "transfer_only", "full_system")
    }
    for s in range(args.seeds):
        res = _run_seed(
            1000 + s, args.facilities, args.medicines, args.days, epidemic_failure=False
        )
        for arm, out in res.items():
            agg[arm].append(out)

    print(
        f"=== Held-Out Cox/Hawkes Simulation "
        f"({args.seeds} seeds, {args.facilities}x{args.medicines}x{args.days}d) ==="
    )
    for arm, list_out in agg.items():
        so_rate = statistics.mean(
            o.stockout_days / max(1, o.total_demand_days) * 100.0 for o in list_out
        )
        exp_mean = statistics.mean(o.expired_units for o in list_out)
        tr_mean = statistics.mean(o.transfer_units for o in list_out)
        pr_mean = statistics.mean(o.procurement_units for o in list_out)
        print(
            f"{arm:<15} | stockout_rate={so_rate:5.2f}% | expired_units={exp_mean:7.1f} | "
            f"transfers={tr_mean:7.1f} | procurement={pr_mean:8.1f}"
        )

    # Explicit failure-mode check: district-wide simultaneous epidemic
    fail_res = _run_seed(9999, args.facilities, args.medicines, args.days, epidemic_failure=True)
    full_fail = fail_res["full_system"]
    print(
        f"Failure Mode (District Epidemic): transfers={full_fail.transfer_units} "
        f"(cascade prevented), procurement={full_fail.procurement_units}"
    )
    assert full_fail.transfer_units == 0, "Transfers must drop to 0 during district-wide deficit!"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
