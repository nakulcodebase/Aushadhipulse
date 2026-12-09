"""Transfer-before-buy bounded knapsack procurement planner (R7, ADR-007)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from uuid import UUID

from app.domain.master_data import Medicine


@dataclass(frozen=True)
class ProcurementCandidate:
    """Facility-medicine replenishment need prior to MOQ & budget optimization."""

    facility_id: UUID
    medicine: Medicine
    on_hand_base: int
    in_transit_base: int
    inbound_transfer_offset: int
    daily_demand: float
    safety_stock: int
    stockout_probability: float


@dataclass(frozen=True)
class ProcurementRecommendation:
    """Transfer-adjusted purchase order recommendation."""

    facility_id: UUID
    medicine_id: UUID
    gross_deficit_base: int
    inbound_transfer_offset: int
    net_deficit_base: int
    recommended_qty_base: int
    baseline_without_transfer_qty: int
    total_cost: float
    procurement_savings_inr: float
    risk_reduction_score: float


def plan_transfer_before_buy_knapsack(
    candidates: tuple[ProcurementCandidate, ...],
    procurement_budget_inr: float,
    max_shelf_life_cover_days: int = 90,
) -> tuple[ProcurementRecommendation, ...]:
    """Offset gross needs by inbound transfers, round to MOQ, and solve 0-1/bounded knapsack."""
    items: list[tuple[ProcurementCandidate, int, int, int, int, float, float]] = []

    for c in candidates:
        horizon = c.medicine.horizon_days
        target = c.daily_demand * horizon + float(c.safety_stock)
        gross_deficit = max(0, math.ceil(target - float(c.on_hand_base + c.in_transit_base)))
        net_deficit = max(0, gross_deficit - c.inbound_transfer_offset)
        if net_deficit <= 0:
            continue

        moq = max(1, c.medicine.moq_base_units)
        baseline_qty = math.ceil(gross_deficit / moq) * moq
        rec_qty = math.ceil(net_deficit / moq) * moq

        # Guard against ordering more than recipient can absorb within shelf life
        max_absorbable = max(moq, math.floor(c.daily_demand * max_shelf_life_cover_days))
        rec_qty = min(rec_qty, (max_absorbable // moq) * moq or moq)

        cost = round(rec_qty * c.medicine.unit_cost, 2)
        value = (
            c.medicine.ven_class.weight
            * max(0.05, c.stockout_probability)
            * (net_deficit / max(1.0, c.daily_demand))
        )
        items.append((c, gross_deficit, net_deficit, rec_qty, baseline_qty, cost, value))

    if not items or procurement_budget_inr <= 0.0:
        return ()

    # Discretize budget to INR 100 units for DP knapsack, with greedy ratio fallback if huge
    scale = 100.0
    cap = math.floor(procurement_budget_inr / scale)
    if cap <= 20000:
        n = len(items)
        dp = [0.0] * (cap + 1)
        keep: list[list[bool]] = [[False] * (cap + 1) for _ in range(n)]
        for i, (_, _, _, _, _, cost, val) in enumerate(items):
            w = max(1, math.ceil(cost / scale))
            if w > cap:
                continue
            for b in range(cap, w - 1, -1):
                if dp[b - w] + val > dp[b]:
                    dp[b] = dp[b - w] + val
                    keep[i][b] = True

        chosen_indices: set[int] = set()
        b_rem = cap
        for i in range(n - 1, -1, -1):
            if keep[i][b_rem]:
                chosen_indices.add(i)
                w = max(1, math.ceil(items[i][5] / scale))
                b_rem -= w
    else:
        chosen_indices = set()
        rem_budget = procurement_budget_inr
        ranked = sorted(
            range(len(items)),
            key=lambda idx: items[idx][6] / max(0.01, items[idx][5]),
            reverse=True,
        )
        for idx in ranked:
            if items[idx][5] <= rem_budget:
                chosen_indices.add(idx)
                rem_budget -= items[idx][5]

    recs: list[ProcurementRecommendation] = []
    for idx in sorted(chosen_indices):
        c, gross_def, net_def, rec_qty, baseline_qty, cost, val = items[idx]
        savings = round(max(0.0, (baseline_qty - rec_qty) * c.medicine.unit_cost), 2)
        recs.append(
            ProcurementRecommendation(
                facility_id=c.facility_id,
                medicine_id=c.medicine.id,
                gross_deficit_base=gross_def,
                inbound_transfer_offset=c.inbound_transfer_offset,
                net_deficit_base=net_def,
                recommended_qty_base=rec_qty,
                baseline_without_transfer_qty=baseline_qty,
                total_cost=cost,
                procurement_savings_inr=savings,
                risk_reduction_score=round(val, 3),
            )
        )
    return tuple(recs)
