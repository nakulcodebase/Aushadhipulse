"""Simulated golden-fixture relational table seeder helpers for PostgreSQL and SQLite."""

from __future__ import annotations

import json
from uuid import uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.adapters.postgres.models import (
    FacilityLaneModel,
    FacilityModel,
    InventoryBatchModel,
    InventoryLedgerModel,
    MaterializedRiskSummaryModel,
    MedicineModel,
    ProcurementProposalModel,
    RelayCorridorModel,
    StockPositionModel,
    TransferProposalModel,
    UserModel,
)
from app.application.security import hash_password
from app.domain.governance import Role
from app.fixtures.loader import LoadedFixture, load_golden_fixture


def _clear_operational_tables(session: Session) -> None:
    """Clear derived and mutable operational tables prior to fixture load."""
    for model in (
        ProcurementProposalModel,
        TransferProposalModel,
        MaterializedRiskSummaryModel,
        StockPositionModel,
        RelayCorridorModel,
        FacilityLaneModel,
    ):
        session.execute(delete(model))

    if session.bind is not None and session.bind.dialect.name == "postgresql":
        session.execute(text("TRUNCATE inventory_ledger CASCADE;"))
        session.execute(delete(InventoryBatchModel))
        session.execute(delete(MedicineModel))
        return

    for batch in session.scalars(select(InventoryBatchModel)).all():
        has_ledger = session.scalar(
            select(InventoryLedgerModel.id)
            .where(InventoryLedgerModel.batch_id == batch.id)
            .limit(1)
        )
        if has_ledger is None:
            session.delete(batch)
        else:
            batch.on_hand_base = 0
            batch.reserved_base = 0

    for med in session.scalars(select(MedicineModel)).all():
        has_ledger = session.scalar(
            select(InventoryLedgerModel.id)
            .where(InventoryLedgerModel.medicine_id == med.id)
            .limit(1)
        )
        if has_ledger is None:
            session.delete(med)
        else:
            med.sku = f"ARCHIVE-{med.sku}-{str(med.id)[:6]}"
    session.flush()


def _sync_facilities(session: Session, fx: LoadedFixture) -> None:
    """Synchronize facility master rows with the chosen simulated fixture."""
    for user in session.scalars(select(UserModel)).all():
        user.facility_id = None
    session.flush()

    for fac in fx.facilities:
        by_code = session.scalar(select(FacilityModel).where(FacilityModel.code == fac.code))
        if by_code is not None and by_code.id != fac.id:
            if session.bind is not None and session.bind.dialect.name == "postgresql":
                session.execute(text("TRUNCATE inventory_ledger CASCADE;"))
            has_ledger = session.scalar(
                select(InventoryLedgerModel.id)
                .where(InventoryLedgerModel.facility_id == by_code.id)
                .limit(1)
            )
            if has_ledger is None:
                session.delete(by_code)
            else:
                by_code.code = f"ARCHIVE-{by_code.code}-{str(by_code.id)[:6]}"
            session.flush()

        existing = session.get(FacilityModel, fac.id)
        if existing is None:
            session.add(
                FacilityModel(
                    id=fac.id,
                    code=fac.code,
                    name=fac.name,
                    tier=fac.tier.value,
                    region=fac.region,
                    has_cold_chain=fac.has_cold_chain,
                    is_cold_chain_verified=fac.is_cold_chain_verified,
                    is_controlled_licensed=fac.is_controlled_licensed,
                    catchment_pop=fac.catchment_pop,
                    procurement_budget_remaining=fac.procurement_budget_remaining,
                    transport_budget_remaining=fac.transport_budget_remaining,
                    last_verified_at=fac.last_verified_at,
                )
            )
        else:
            existing.code = fac.code
            existing.name = fac.name
            existing.region = fac.region
            existing.is_cold_chain_verified = fac.is_cold_chain_verified


def _sync_demo_users(session: Session, fx: LoadedFixture) -> None:
    """Ensure simulated demo staff accounts align with the active fixture facility UUIDs."""
    region = fx.facilities[0].region
    fac_a_id = fx.facilities_by_code["FAC-A"].id
    fac_b_id = fx.facilities_by_code["FAC-B"].id
    fac_c_id = fx.facilities_by_code["FAC-C"].id
    demo_pw_hash = hash_password("DemoPass#2026")
    demo_users = [
        ("pharmacist_a", "Pharmacist Rampur (Demo)", Role.PHARMACIST, fac_a_id),
        ("pharmacist_b", "Pharmacist Shivpuri (Demo)", Role.PHARMACIST, fac_b_id),
        ("pharmacist_c", "Pharmacist Kolaras (Demo)", Role.PHARMACIST, fac_c_id),
        ("manager_a", "Manager FAC-A (Demo)", Role.FACILITY_MANAGER, fac_a_id),
        ("manager_b", "Manager FAC-B (Demo)", Role.FACILITY_MANAGER, fac_b_id),
        ("approver_reg", "Regional Approver (Demo)", Role.REGIONAL_APPROVER, None),
        ("auditor_1", "District Auditor (Demo)", Role.AUDITOR, None),
        ("admin_1", "Platform Admin (Demo)", Role.ADMIN, None),
    ]
    for uname, dname, urole, f_id in demo_users:
        existing_user = session.scalar(select(UserModel).where(UserModel.username == uname))
        if existing_user is None:
            session.add(
                UserModel(
                    id=uuid4(),
                    username=uname,
                    display_name=dname,
                    password_hash=demo_pw_hash,
                    role=urole.value,
                    facility_id=f_id,
                    region=region,
                    is_active=True,
                )
            )
        else:
            existing_user.facility_id = f_id
            existing_user.region = region
    session.flush()


def _insert_network_and_positions(session: Session, fx: LoadedFixture) -> None:
    """Insert fixture medicines, lanes, relays, stock positions, and inventory batches."""
    for med in fx.medicines:
        session.add(
            MedicineModel(
                id=med.id,
                sku=med.sku,
                name=med.name,
                inn_group=med.inn_group,
                synonyms_json=json.dumps(list(med.synonyms)),
                base_unit=med.base_unit,
                units_per_pack=med.units_per_pack,
                pack_label=med.pack_label,
                ven_class=med.ven_class.value,
                aware_class=med.aware_class.value,
                requires_cold_chain=med.requires_cold_chain,
                is_controlled=med.is_controlled,
                min_shelf_life_days=med.min_shelf_life_days,
                unit_cost=med.unit_cost,
                moq_base_units=med.moq_base_units,
                max_transfer_units_per_dispatch=med.max_transfer_units_per_dispatch,
            )
        )
    session.flush()

    for ln in fx.lanes:
        session.add(
            FacilityLaneModel(
                id=ln.id,
                from_facility_id=ln.from_facility_id,
                to_facility_id=ln.to_facility_id,
                distance_km=ln.distance_km,
                transit_days=ln.transit_days,
                fixed_cost=ln.fixed_cost,
                cost_per_unit=ln.cost_per_unit,
                max_units_per_dispatch=ln.max_units_per_dispatch,
                cold_chain_capable=ln.cold_chain_capable,
            )
        )
    for rc in fx.relay_corridors:
        session.add(
            RelayCorridorModel(
                id=rc.id,
                donor_facility_id=rc.donor_facility_id,
                hub_facility_id=rc.hub_facility_id,
                dest_facility_id=rc.dest_facility_id,
                total_distance_km=rc.total_distance_km,
                total_transit_days=rc.total_transit_days,
                fixed_cost=rc.fixed_cost,
                cost_per_unit=rc.cost_per_unit,
                max_units_per_dispatch=rc.max_units_per_dispatch,
                cold_chain_capable=rc.cold_chain_capable,
            )
        )
    for st_list in fx.states_by_med.values():
        for st in st_list:
            session.add(
                StockPositionModel(
                    facility_id=st.facility.id,
                    medicine_id=st.position.medicine_id,
                    stock_version=st.position.stock_version,
                    on_hand_base=st.position.on_hand_base,
                    reserved_base=st.position.reserved_base,
                    in_transit_base=st.position.in_transit_base,
                    quarantined_base=st.position.quarantined_base,
                    daily_demand=st.daily_demand,
                    safety_stock=st.safety_stock,
                    confidence=st.confidence,
                    outbound_frozen=st.position.outbound_frozen,
                    has_negative_collision=st.position.has_negative_collision,
                    is_dirty=True,
                    last_count_at=st.position.last_count_at,
                )
            )
            for batch in st.batches:
                session.add(
                    InventoryBatchModel(
                        id=batch.id,
                        facility_id=batch.facility_id,
                        medicine_id=batch.medicine_id,
                        batch_number=batch.batch_number,
                        on_hand_base=batch.on_hand_base,
                        reserved_base=batch.reserved_base,
                        expiry_date=batch.expiry_date,
                        is_quarantined=batch.is_quarantined,
                    )
                )
    session.flush()


def seed_fixture_into_session(session: Session, fixture_id: str) -> None:
    """Replace operational tables cleanly with the specified simulated golden fixture."""
    fx = load_golden_fixture(fixture_id)
    _clear_operational_tables(session)
    _sync_facilities(session, fx)
    _sync_demo_users(session, fx)
    _insert_network_and_positions(session, fx)
