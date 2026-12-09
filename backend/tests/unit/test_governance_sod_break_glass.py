"""Unit & property tests for 10-state governance, SoD across delegation, and Break-Glass."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from app.domain.governance import (
    ActorContext,
    GovernanceViolation,
    Role,
    TransferProposal,
    TransferStatus,
    approve_break_glass,
    approve_transfer,
    check_segregation_of_duties,
    dispatch_transfer,
    donor_confirm_transfer,
    receive_transfer,
    submit_for_approval,
)
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import VenClass
from hypothesis import given, settings
from hypothesis import strategies as st


def _sample_state() -> tuple[datetime, StockPosition, InventoryBatch, TransferProposal]:
    t0 = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
    fac_b, fac_a, med_id, batch_id, prop_by = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    pos = StockPosition(fac_b, med_id, 1, 2400, 700, 0, 0, t0)
    batch = InventoryBatch(batch_id, fac_b, med_id, "B-EXP-01", 1100, 700, date(2026, 12, 21))
    prop = TransferProposal(
        id=uuid4(),
        fixture_id="operational_multibatch",
        medicine_id=med_id,
        from_facility_id=fac_b,
        via_relay_facility_id=None,
        relay_corridor_id=None,
        to_facility_id=fac_a,
        batch_id=batch_id,
        quantity_base=700,
        received_qty_base=0,
        status=TransferStatus.DRAFT,
        source_stock_version=1,
        model_version="milp-highs-v1",
        ven_class=VenClass.V,
        proposed_by=prop_by,
    )
    return t0, pos, batch, prop


@pytest.mark.unit
def test_full_transfer_state_machine_and_partial_receipt() -> None:
    t0, pos, batch, prop = _sample_state()
    pending = submit_for_approval(prop, t0)
    assert pending.status is TransferStatus.PENDING_APPROVAL
    assert pending.expires_at == t0 + timedelta(hours=4)

    approver = ActorContext(uuid4(), "approver_reg", Role.REGIONAL_APPROVER, None, "SHIVPURI")
    approved = approve_transfer(
        pending, approver, pos, batch, 60.0, 149, 14, 0.95, t0 + timedelta(minutes=10)
    )
    assert approved.status is TransferStatus.APPROVED

    pharm_b = ActorContext(
        uuid4(), "pharmacist_b", Role.PHARMACIST, prop.from_facility_id, "SHIVPURI"
    )
    confirmed = donor_confirm_transfer(approved, pharm_b)
    assert confirmed.status is TransferStatus.DONOR_CONFIRMED

    mgr_b = ActorContext(
        uuid4(), "manager_b", Role.FACILITY_MANAGER, prop.from_facility_id, "SHIVPURI"
    )
    dispatched = dispatch_transfer(
        confirmed, mgr_b, pos, batch, 60.0, 149, 14, 0.95, t0 + timedelta(minutes=20)
    )
    assert dispatched.status is TransferStatus.DISPATCHED

    pharm_a = ActorContext(
        uuid4(), "pharmacist_a", Role.PHARMACIST, prop.to_facility_id, "SHIVPURI"
    )
    partial = receive_transfer(dispatched, pharm_a, 650)
    assert partial.status is TransferStatus.PARTIALLY_RECEIVED
    assert partial.received_qty_base == 650


@pytest.mark.unit
def test_break_glass_excludes_admin_and_requires_mgr_plus_approver() -> None:
    t0, pos, batch, prop = _sample_state()
    pending = submit_for_approval(prop, t0)
    mgr_b = ActorContext(
        uuid4(), "manager_b", Role.FACILITY_MANAGER, prop.from_facility_id, "SHIVPURI"
    )
    approver = ActorContext(uuid4(), "approver_reg", Role.REGIONAL_APPROVER, None, "SHIVPURI")
    admin = ActorContext(uuid4(), "admin_1", Role.ADMIN, None, "SHIVPURI")

    # Erratum #6: ADMIN must be strictly rejected as break-glass co-signer
    with pytest.raises(GovernanceViolation) as exc_info:
        approve_break_glass(
            pending, mgr_b, admin, "Critical rural network outage",
            pos, batch, 60.0, 149, 14, 0.95, t0,
        )
    assert exc_info.value.code == "BREAK_GLASS_ROLE_FORBIDDEN"

    # Valid FACILITY_MANAGER + REGIONAL_APPROVER succeeds and sets 24h audit escalation
    approved = approve_break_glass(
        pending, mgr_b, approver, "Critical Vital stockout during 2G outage",
        pos, batch, 60.0, 149, 14, 0.95, t0,
    )
    assert approved.status is TransferStatus.APPROVED
    assert approved.is_break_glass is True
    assert approved.escalated_at == t0 + timedelta(hours=24)


@pytest.mark.unit
def test_delegated_proposer_cannot_self_approve() -> None:
    proposer_id = uuid4()
    delegate_actor = ActorContext(
        id=uuid4(),
        username="delegate_approver",
        role=Role.REGIONAL_APPROVER,
        facility_id=None,
        region="SHIVPURI",
        delegated_from_id=proposer_id,
    )
    with pytest.raises(GovernanceViolation) as exc:
        check_segregation_of_duties(delegate_actor, proposer_id)
    assert exc.value.code == "SEGREGATION_OF_DUTIES_VIOLATION"


@pytest.mark.property
@given(
    role=st.sampled_from(list(Role)),
    same_user=st.booleans(),
    delegated_from_proposer=st.booleans(),
)
@settings(max_examples=50)
def test_sod_property_never_allows_self_approval(
    role: Role, same_user: bool, delegated_from_proposer: bool
) -> None:
    """Property: Whenever actor == proposer or delegated_from == proposer, SoD blocks approval."""
    proposer_id = uuid4()
    actor_id = proposer_id if same_user else uuid4()
    delegated_from = proposer_id if delegated_from_proposer else None
    actor = ActorContext(actor_id, "actor", role, uuid4(), "SHIVPURI", delegated_from)
    if same_user or delegated_from_proposer:
        with pytest.raises(GovernanceViolation):
            check_segregation_of_duties(actor, proposer_id)
    else:
        check_segregation_of_duties(actor, proposer_id)
