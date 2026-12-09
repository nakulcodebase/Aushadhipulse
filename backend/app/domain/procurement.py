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


@dataclass(frozen=True)
class _KnapsackItem:
    candidate: ProcurementCandidate
    gross_deficit: int
    net_deficit: int
    rec_qty: int
    baseline_qty: int
    cost: float
    value: float


def _build_knapsack_item(
    c: ProcurementCandidate, max_shelf_life_cover_days: int
) -> _KnapsackItem | None:
    """Convert raw replenishment deficit into an MOQ-rounded, shelf-life-capped item."""
    target = c.daily_demand * c.medicine.horizon_days + float(c.safety_stock)
    gross_deficit = max(0, math.ceil(target - float(c.on_hand_base + c.in_transit_base)))
    net_deficit = max(0, gross_deficit - c.inbound_transfer_offset)
    if net_deficit <= 0:
        return None

    moq = max(1, c.medicine.moq_base_units)
    baseline_qty = math.ceil(gross_deficit / moq) * moq
    rec_qty = math.ceil(net_deficit / moq) * moq
    max_absorbable = max(moq, math.floor(c.daily_demand * max_shelf_life_cover_days))
    rec_qty = min(rec_qty, (max_absorbable // moq) * moq or moq)

    cost = round(rec_qty * c.medicine.unit_cost, 2)
    value = (
        c.medicine.ven_class.weight
        * max(0.05, c.stockout_probability)
        * (net_deficit / max(1.0, c.daily_demand))
    )
    return _KnapsackItem(c, gross_deficit, net_deficit, rec_qty, baseline_qty, cost, value)


def _select_dp(items: list[_KnapsackItem], cap: int, scale: float) -> set[int]:
    """Exact 0-1 dynamic programming selection over INR-discretized budget."""
    n = len(items)
    dp = [0.0] * (cap + 1)
    keep: list[list[bool]] = [[False] * (cap + 1) for _ in range(n)]
    for i, item in enumerate(items):
        w = max(1, math.ceil(item.cost / scale))
        if w > cap:
            continue
        for b in range(cap, w - 1, -1):
            if dp[b - w] + item.value > dp[b]:
                dp[b] = dp[b - w] + item.value
                keep[i][b] = True

    chosen: set[int] = set()
    b_rem = cap
    for i in range(n - 1, -1, -1):
        if keep[i][b_rem]:
            chosen.add(i)
            b_rem -= max(1, math.ceil(items[i].cost / scale))
    return chosen


def _select_greedy(items: list[_KnapsackItem], budget_inr: float) -> set[int]:
    """Value-per-rupee greedy fallback when budget scale exceeds DP table bound."""
    chosen: set[int] = set()
    rem_budget = budget_inr
    ranked = sorted(
        range(len(items)),
        key=lambda idx: items[idx].value / max(0.01, items[idx].cost),
        reverse=True,
    )
    for idx in ranked:
        if items[idx].cost <= rem_budget:
            chosen.add(idx)
            rem_budget -= items[idx].cost
    return chosen


def plan_transfer_before_buy_knapsack(
    candidates: tuple[ProcurementCandidate, ...],
    procurement_budget_inr: float,
    max_shelf_life_cover_days: int = 90,
) -> tuple[ProcurementRecommendation, ...]:
    """Offset gross needs by inbound transfers, round to MOQ, and solve 0-1 knapsack."""
    if procurement_budget_inr <= 0.0:
        return ()

    items = [
        built
        for c in candidates
        if (built := _build_knapsack_item(c, max_shelf_life_cover_days)) is not None
    ]
    if not items:
        return ()

    scale = 100.0
    cap = math.floor(procurement_budget_inr / scale)
    chosen_indices = (
        _select_dp(items, cap, scale)
        if cap <= 20000
        else _select_greedy(items, procurement_budget_inr)
    )

    return tuple(
        ProcurementRecommendation(
            facility_id=items[idx].candidate.facility_id,
            medicine_id=items[idx].candidate.medicine.id,
            gross_deficit_base=items[idx].gross_deficit,
            inbound_transfer_offset=items[idx].candidate.inbound_transfer_offset,
            net_deficit_base=items[idx].net_deficit,
            recommended_qty_base=items[idx].rec_qty,
            baseline_without_transfer_qty=items[idx].baseline_qty,
            total_cost=items[idx].cost,
            procurement_savings_inr=round(
                max(
                    0.0,
                    (items[idx].baseline_qty - items[idx].rec_qty)
                    * items[idx].candidate.medicine.unit_cost,
                ),
                2,
            ),
            risk_reduction_score=round(items[idx].value, 3),
        )
        for idx in sorted(chosen_indices)
    )
