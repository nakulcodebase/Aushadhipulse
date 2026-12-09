"""Batch-level FEFO expiry simulation and rescue/dispense directives (R4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from app.domain.ledger import InventoryBatch


class ExpiryDirective(StrEnum):
    """Actionable expiry mitigation directive."""

    RESCUE_TRANSFER = "RESCUE_TRANSFER"
    PRIORITIZE_DISPENSE = "PRIORITIZE_DISPENSE"
    RETURN_OR_WRITEOFF = "RETURN_OR_WRITEOFF"
    HEALTHY = "HEALTHY"


@dataclass(frozen=True)
class BatchExpiryProjection:
    """FEFO depletion outcome for a single lot over a simulation horizon."""

    batch_id: UUID
    batch_number: str
    expiry_date: date
    days_to_expiry: int
    initial_unreserved_base: int
    projected_dispensed_base: float
    projected_expired_base: float
    projected_wastage_value_inr: float
    directive: ExpiryDirective


@dataclass(frozen=True)
class FacilityExpirySummary:
    """Aggregated FEFO wastage projection for one facility-medicine pair."""

    facility_id: UUID
    medicine_id: UUID
    horizon_days: int
    total_projected_expired_base: float
    total_wastage_value_inr: float
    batch_projections: tuple[BatchExpiryProjection, ...]


def _step_fefo_day(
    active: list[InventoryBatch],
    today: date,
    day_offset: int,
    rate: float,
    remaining_by_batch: dict[UUID, float],
    dispensed_by_batch: dict[UUID, float],
    expired_by_batch: dict[UUID, float],
) -> None:
    """Deplete one day of FEFO demand and expire batches reaching shelf-life end."""
    demand_left = rate
    for b in active:
        if (b.expiry_date - today).days - day_offset <= 0:
            continue
        avail = remaining_by_batch[b.id]
        if avail <= 0.0 or demand_left <= 0.0:
            continue
        take = min(avail, demand_left)
        remaining_by_batch[b.id] -= take
        dispensed_by_batch[b.id] += take
        demand_left -= take

    for b in active:
        if (b.expiry_date - today).days - (day_offset + 1) <= 0 and remaining_by_batch[b.id] > 0.0:
            expired_by_batch[b.id] += remaining_by_batch[b.id]
            remaining_by_batch[b.id] = 0.0


def _classify_expiry_directive(
    days_to_exp: int,
    exp_qty: float,
    disp_qty: float,
    horizon_days: int,
    min_shelf_life_days: int,
) -> ExpiryDirective:
    """Classify actionable FEFO directive from projected batch wastage and horizon."""
    if days_to_exp <= 0 or (exp_qty > 0.0 and days_to_exp <= min_shelf_life_days):
        return ExpiryDirective.RETURN_OR_WRITEOFF
    if exp_qty > 0.0:
        return ExpiryDirective.RESCUE_TRANSFER
    if days_to_exp <= horizon_days and disp_qty > 0.0:
        return ExpiryDirective.PRIORITIZE_DISPENSE
    return ExpiryDirective.HEALTHY


def simulate_fefo_expiry(
    facility_id: UUID,
    medicine_id: UUID,
    batches: tuple[InventoryBatch, ...],
    daily_demand: float,
    today: date,
    horizon_days: int,
    unit_cost: float,
    min_shelf_life_days: int = 3,
) -> FacilityExpirySummary:
    """Simulate First-Expired, First-Out (FEFO) batch depletion over horizon_days."""
    active = sorted(
        (b for b in batches if not b.is_quarantined and b.unreserved_base > 0),
        key=lambda b: b.expiry_date,
    )

    rate = max(0.0, daily_demand)
    remaining_by_batch: dict[UUID, float] = {b.id: float(b.unreserved_base) for b in active}
    dispensed_by_batch: dict[UUID, float] = {b.id: 0.0 for b in active}
    expired_by_batch: dict[UUID, float] = {b.id: 0.0 for b in active}

    for day_offset in range(horizon_days):
        _step_fefo_day(
            active,
            today,
            day_offset,
            rate,
            remaining_by_batch,
            dispensed_by_batch,
            expired_by_batch,
        )

    projections: list[BatchExpiryProjection] = []
    total_expired = 0.0
    total_value = 0.0

    for b in active:
        days_to_exp = (b.expiry_date - today).days
        exp_qty = round(expired_by_batch[b.id], 2)
        disp_qty = round(dispensed_by_batch[b.id], 2)
        val = round(exp_qty * unit_cost, 2)
        total_expired += exp_qty
        total_value += val
        projections.append(
            BatchExpiryProjection(
                batch_id=b.id,
                batch_number=b.batch_number,
                expiry_date=b.expiry_date,
                days_to_expiry=days_to_exp,
                initial_unreserved_base=b.unreserved_base,
                projected_dispensed_base=disp_qty,
                projected_expired_base=exp_qty,
                projected_wastage_value_inr=val,
                directive=_classify_expiry_directive(
                    days_to_exp, exp_qty, disp_qty, horizon_days, min_shelf_life_days
                ),
            )
        )

    return FacilityExpirySummary(
        facility_id=facility_id,
        medicine_id=medicine_id,
        horizon_days=horizon_days,
        total_projected_expired_base=round(total_expired, 2),
        total_wastage_value_inr=round(total_value, 2),
        batch_projections=tuple(projections),
    )
