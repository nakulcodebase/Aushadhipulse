"""Append-only inventory ledger, batch balances, monotonic stock_version, and ATP."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID


class MovementType(StrEnum):
    """Canonical immutable ledger movement types (R1)."""

    RECEIPT = "RECEIPT"
    DISPENSE = "DISPENSE"
    TRANSFER_OUT = "TRANSFER_OUT"
    TRANSFER_IN = "TRANSFER_IN"
    IN_TRANSIT_WRITE_OFF = "IN_TRANSIT_WRITE_OFF"
    ADJUSTMENT = "ADJUSTMENT"
    EXPIRY_WRITE_OFF = "EXPIRY_WRITE_OFF"


@dataclass(frozen=True)
class LedgerEvent:
    """Immutable inventory movement event with dual timestamps."""

    id: UUID
    facility_id: UUID
    medicine_id: UUID
    batch_id: UUID | None
    movement_type: MovementType
    quantity_delta_base: int
    reference_id: str
    idempotency_key: str
    client_occurred_at: datetime
    server_recorded_at: datetime
    is_negative_collision: bool = False


@dataclass(frozen=True)
class InventoryBatch:
    """Lot-level inventory balance."""

    id: UUID
    facility_id: UUID
    medicine_id: UUID
    batch_number: str
    on_hand_base: int
    reserved_base: int
    expiry_date: date
    is_quarantined: bool = False

    @property
    def unreserved_base(self) -> int:
        """Available unreserved stock in this lot."""
        return max(0, self.on_hand_base - self.reserved_base)

    def remaining_shelf_life_days(self, as_of: date) -> int:
        """Calendar days remaining until expiry."""
        return (self.expiry_date - as_of).days


@dataclass(frozen=True)
class StockPosition:
    """Derived facility-medicine stock position with monotonic stock_version."""

    facility_id: UUID
    medicine_id: UUID
    stock_version: int
    on_hand_base: int
    reserved_base: int
    in_transit_base: int
    quarantined_base: int
    last_count_at: datetime | None
    outbound_frozen: bool = False
    has_negative_collision: bool = False

    @property
    def unreserved_base(self) -> int:
        """Unreserved physical stock on hand."""
        return max(0, self.on_hand_base - self.reserved_base)

    def compute_atp(self, horizon_demand_base: float, safety_stock_base: int) -> float:
        """Compute Available-To-Promise surplus above local horizon demand + safety stock."""
        return float(self.on_hand_base - self.reserved_base) - (
            horizon_demand_base + float(safety_stock_base)
        )


def apply_ledger_event(
    position: StockPosition,
    batches: tuple[InventoryBatch, ...],
    event: LedgerEvent,
) -> tuple[StockPosition, tuple[InventoryBatch, ...], LedgerEvent]:
    """Apply an append-only ledger movement deterministically without negative stock."""
    if event.facility_id != position.facility_id or event.medicine_id != position.medicine_id:
        raise ValueError("LedgerEvent facility/medicine mismatch")

    new_on_hand = position.on_hand_base
    new_in_transit = position.in_transit_base
    new_quarantined = position.quarantined_base
    collision = False
    frozen = position.outbound_frozen

    if event.movement_type in {
        MovementType.RECEIPT,
        MovementType.DISPENSE,
        MovementType.TRANSFER_OUT,
        MovementType.ADJUSTMENT,
        MovementType.EXPIRY_WRITE_OFF,
    }:
        candidate = position.on_hand_base + event.quantity_delta_base
        if candidate < 0:
            # Clamp on_hand at 0, flag negative collision, freeze outbound transfers
            new_on_hand = 0
            collision = True
            frozen = True
        else:
            new_on_hand = candidate
        if event.movement_type == MovementType.EXPIRY_WRITE_OFF and event.quantity_delta_base < 0:
            new_quarantined = max(0, new_quarantined + event.quantity_delta_base)

    elif event.movement_type == MovementType.TRANSFER_IN:
        if event.quantity_delta_base < 0:
            raise ValueError("TRANSFER_IN quantity_delta_base must be non-negative")
        new_on_hand = position.on_hand_base + event.quantity_delta_base
        new_in_transit = max(0, position.in_transit_base - event.quantity_delta_base)

    elif event.movement_type == MovementType.IN_TRANSIT_WRITE_OFF:
        delta = abs(event.quantity_delta_base)
        new_in_transit = max(0, position.in_transit_base - delta)

    updated_batches: list[InventoryBatch] = []
    for batch in batches:
        if event.batch_id is not None and batch.id == event.batch_id:
            if event.movement_type != MovementType.IN_TRANSIT_WRITE_OFF:
                b_on_hand = max(0, batch.on_hand_base + event.quantity_delta_base)
                updated_batches.append(replace(batch, on_hand_base=b_on_hand))
            else:
                updated_batches.append(batch)
        else:
            updated_batches.append(batch)

    updated_position = replace(
        position,
        stock_version=position.stock_version + 1,
        on_hand_base=new_on_hand,
        in_transit_base=new_in_transit,
        quarantined_base=new_quarantined,
        outbound_frozen=frozen,
        has_negative_collision=position.has_negative_collision or collision,
        last_count_at=(
            event.server_recorded_at
            if event.movement_type == MovementType.ADJUSTMENT
            else position.last_count_at
        ),
    )
    recorded_event = replace(event, is_negative_collision=collision)
    return updated_position, tuple(updated_batches), recorded_event


def reserve_batch_stock(
    position: StockPosition,
    batches: tuple[InventoryBatch, ...],
    batch_id: UUID,
    quantity_base: int,
) -> tuple[StockPosition, tuple[InventoryBatch, ...]]:
    """Acquire an ATP reservation lock on a specific batch."""
    if quantity_base <= 0:
        raise ValueError("quantity_base must be positive")
    updated: list[InventoryBatch] = []
    found = False
    for batch in batches:
        if batch.id == batch_id:
            found = True
            if batch.is_quarantined:
                raise ValueError("Cannot reserve quarantined batch")
            if batch.unreserved_base < quantity_base:
                raise ValueError("Insufficient unreserved batch stock")
            updated.append(replace(batch, reserved_base=batch.reserved_base + quantity_base))
        else:
            updated.append(batch)
    if not found:
        raise ValueError("Target batch not found")
    updated_pos = replace(
        position,
        stock_version=position.stock_version + 1,
        reserved_base=position.reserved_base + quantity_base,
    )
    return updated_pos, tuple(updated)


def release_batch_reservation(
    position: StockPosition,
    batches: tuple[InventoryBatch, ...],
    batch_id: UUID,
    quantity_base: int,
) -> tuple[StockPosition, tuple[InventoryBatch, ...]]:
    """Release an existing ATP reservation lock on a specific batch."""
    if quantity_base <= 0:
        raise ValueError("quantity_base must be positive")
    updated: list[InventoryBatch] = []
    for batch in batches:
        if batch.id == batch_id:
            updated.append(
                replace(batch, reserved_base=max(0, batch.reserved_base - quantity_base))
            )
        else:
            updated.append(batch)
    updated_pos = replace(
        position,
        stock_version=position.stock_version + 1,
        reserved_base=max(0, position.reserved_base - quantity_base),
    )
    return updated_pos, tuple(updated)
