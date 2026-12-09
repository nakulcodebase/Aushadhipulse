"""Loader converting golden fixture JSON definitions into pure domain dataclasses."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from app.domain.expiry import simulate_fefo_expiry
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import AwareClass, Facility, FacilityTier, Medicine, VenClass
from app.domain.optimizer import (
    FacilityMedicineState,
    RelayCorridor,
    TransportLane,
    VehicleRouteSpec,
)

FIXTURES_DIR = pathlib.Path(__file__).resolve().parent


@dataclass(frozen=True)
class LoadedFixture:
    """In-memory domain representation of a golden fixture."""

    fixture_id: str
    name: str
    reference_date: date
    facilities: tuple[Facility, ...]
    facilities_by_id: dict[UUID, Facility]
    facilities_by_code: dict[str, Facility]
    medicines: tuple[Medicine, ...]
    medicines_by_sku: dict[str, Medicine]
    lanes: tuple[TransportLane, ...]
    relay_corridors: tuple[RelayCorridor, ...]
    routes: tuple[VehicleRouteSpec, ...]
    states_by_med: dict[UUID, tuple[FacilityMedicineState, ...]]


def load_golden_fixture(fixture_id: str) -> LoadedFixture:
    """Load `problem_statement_xyz` or `operational_multibatch` into domain types."""
    path = FIXTURES_DIR / f"{fixture_id}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    ref_date = date.fromisoformat(raw["reference_date"])
    ref_dt = datetime(ref_date.year, ref_date.month, ref_date.day, 9, 0, tzinfo=UTC)

    facilities = tuple(
        Facility(
            id=UUID(f["id"]),
            code=f["code"],
            name=f["name"],
            tier=FacilityTier(f["tier"]),
            region=f["region"],
            has_cold_chain=f["has_cold_chain"],
            is_cold_chain_verified=f["is_cold_chain_verified"],
            is_controlled_licensed=f["is_controlled_licensed"],
            catchment_pop=f["catchment_pop"],
            procurement_budget_remaining=f["procurement_budget_remaining"],
            transport_budget_remaining=f["transport_budget_remaining"],
            last_verified_at=ref_dt,
        )
        for f in raw["facilities"]
    )
    fac_by_code = {f.code: f for f in facilities}
    fac_by_id = {f.id: f for f in facilities}

    medicines = tuple(
        Medicine(
            id=UUID(m["id"]),
            sku=m["sku"],
            name=m["name"],
            inn_group=m["inn_group"],
            synonyms=tuple(m["synonyms"]),
            base_unit=m["base_unit"],
            units_per_pack=m["units_per_pack"],
            pack_label=m["pack_label"],
            ven_class=VenClass(m["ven_class"]),
            aware_class=AwareClass(m["aware_class"]),
            requires_cold_chain=m["requires_cold_chain"],
            is_controlled=m["is_controlled"],
            min_shelf_life_days=m["min_shelf_life_days"],
            unit_cost=m["unit_cost"],
            moq_base_units=m["moq_base_units"],
            max_transfer_units_per_dispatch=m.get("max_transfer_units_per_dispatch"),
        )
        for m in raw["medicines"]
    )
    med_by_sku = {m.sku: m for m in medicines}

    lanes = tuple(
        TransportLane(
            id=UUID(ln["id"]),
            from_facility_id=fac_by_code[ln["from"]].id,
            to_facility_id=fac_by_code[ln["to"]].id,
            distance_km=ln["distance_km"],
            transit_days=ln["transit_days"],
            fixed_cost=ln["fixed_cost"],
            cost_per_unit=ln["cost_per_unit"],
            max_units_per_dispatch=ln["max_units"],
            cold_chain_capable=ln.get("cold_chain_capable", True),
        )
        for ln in raw["lanes"]
    )

    relays = tuple(
        RelayCorridor(
            id=UUID(rc["id"]),
            donor_facility_id=fac_by_code[rc["donor"]].id,
            hub_facility_id=fac_by_code[rc["hub"]].id,
            dest_facility_id=fac_by_code[rc["dest"]].id,
            total_distance_km=rc["distance_km"],
            total_transit_days=rc["transit_days"],
            fixed_cost=rc["fixed_cost"],
            cost_per_unit=rc["cost_per_unit"],
            max_units_per_dispatch=rc["max_units"],
            cold_chain_capable=rc.get("cold_chain_capable", True),
        )
        for rc in raw["relay_corridors"]
    )

    routes = tuple(
        VehicleRouteSpec(
            id=ln.id,
            from_facility_id=ln.from_facility_id,
            to_facility_id=ln.to_facility_id,
            max_weight_kg=500.0,
            max_volume_m3=5.0,
            cold_box_slots=10,
        )
        for ln in lanes
    )

    states_by_med: dict[UUID, list[FacilityMedicineState]] = {m.id: [] for m in medicines}
    for pos_raw in raw["positions"]:
        fac = fac_by_code[pos_raw["facility"]]
        med = med_by_sku[pos_raw["medicine"]]
        batches = tuple(
            InventoryBatch(
                id=UUID(b["id"]),
                facility_id=fac.id,
                medicine_id=med.id,
                batch_number=b["batch_number"],
                on_hand_base=b["qty"],
                reserved_base=0,
                expiry_date=ref_date + timedelta(days=b["expiry_days"]),
            )
            for b in pos_raw["batches"]
        )
        total_on_hand = sum(b.on_hand_base for b in batches)
        pos = StockPosition(
            facility_id=fac.id,
            medicine_id=med.id,
            stock_version=1,
            on_hand_base=total_on_hand,
            reserved_base=0,
            in_transit_base=0,
            quarantined_base=0,
            last_count_at=ref_dt,
            outbound_frozen=pos_raw.get("outbound_frozen", False),
        )
        fefo = simulate_fefo_expiry(
            fac.id,
            med.id,
            batches,
            pos_raw["daily_demand"],
            ref_date,
            med.horizon_days,
            med.unit_cost,
        )
        proj_exp_map = {
            bp.batch_id: bp.projected_expired_base
            for bp in fefo.batch_projections
            if bp.projected_expired_base > 0.0
        }
        states_by_med[med.id].append(
            FacilityMedicineState(
                facility=fac,
                position=pos,
                batches=batches,
                daily_demand=pos_raw["daily_demand"],
                safety_stock=pos_raw["safety_stock"],
                confidence=pos_raw["confidence"],
                projected_expiry_by_batch=proj_exp_map,
            )
        )

    return LoadedFixture(
        fixture_id=raw["fixture_id"],
        name=raw["name"],
        reference_date=ref_date,
        facilities=facilities,
        facilities_by_id=fac_by_id,
        facilities_by_code=fac_by_code,
        medicines=medicines,
        medicines_by_sku=med_by_sku,
        lanes=lanes,
        relay_corridors=relays,
        routes=routes,
        states_by_med={k: tuple(v) for k, v in states_by_med.items()},
    )
