"""10-state TOCTOU-hardened transfer lifecycle, SoD, delegation, and break-glass invariants."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import VenClass


class Role(StrEnum):
    """RBAC roles (deny-by-default)."""

    PHARMACIST = "PHARMACIST"
    FACILITY_MANAGER = "FACILITY_MANAGER"
    REGIONAL_APPROVER = "REGIONAL_APPROVER"
    AUDITOR = "AUDITOR"
    ADMIN = "ADMIN"


class TransferStatus(StrEnum):
    """10-state TOCTOU transfer lifecycle (blueprint §4.5)."""

    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    DONOR_CONFIRMED = "DONOR_CONFIRMED"
    CANCELLED = "CANCELLED"
    DISPATCHED = "DISPATCHED"
    RECEIVED = "RECEIVED"
    PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED"
    EXPIRED = "EXPIRED"


class ProcurementStatus(StrEnum):
    """Procurement proposal lifecycle."""

    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ORDERED = "ORDERED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class ActorContext:
    """Authenticated caller identity and facility/region scope."""

    id: UUID
    username: str
    role: Role
    facility_id: UUID | None
    region: str
    delegated_from_id: UUID | None = None


@dataclass(frozen=True)
class TransferProposal:
    """Inter-facility medicine transfer proposal."""

    id: UUID
    fixture_id: str
    medicine_id: UUID
    from_facility_id: UUID
    via_relay_facility_id: UUID | None
    relay_corridor_id: UUID | None
    to_facility_id: UUID
    batch_id: UUID
    quantity_base: int
    received_qty_base: int
    status: TransferStatus
    source_stock_version: int
    model_version: str
    ven_class: VenClass
    proposed_by: UUID
    approved_by: UUID | None = None
    break_glass_cosigner_id: UUID | None = None
    break_glass_reason: str | None = None
    is_break_glass: bool = False
    delegated_to: UUID | None = None
    expires_at: datetime | None = None
    escalated_at: datetime | None = None


class GovernanceViolation(Exception):
    """Domain governance invariant failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def check_segregation_of_duties(actor: ActorContext, proposed_by: UUID) -> None:
    """Enforce approver != proposer, including across out-of-office delegation."""
    if actor.id == proposed_by:
        raise GovernanceViolation(
            "SEGREGATION_OF_DUTIES_VIOLATION",
            "Approver cannot approve their own proposal.",
        )
    if actor.delegated_from_id is not None and actor.delegated_from_id == proposed_by:
        raise GovernanceViolation(
            "SEGREGATION_OF_DUTIES_VIOLATION",
            "Delegated actor cannot self-approve a proposal on behalf of the proposer.",
        )


def check_hard_transfer_invariants(
    proposal: TransferProposal,
    donor_position: StockPosition,
    donor_batch: InventoryBatch,
    donor_daily_demand: float,
    donor_safety_stock: int,
    horizon_days: int,
    data_confidence: float,
    now: datetime,
    require_unreserved: bool,
) -> tuple[bool, str | None]:
    """Revalidate hard TOCTOU invariants (ATP, quarantine, shelf life, confidence, TTL)."""
    if proposal.expires_at is not None and now > proposal.expires_at:
        return False, "PROPOSAL_TTL_EXPIRED"
    if donor_position.outbound_frozen or data_confidence < 0.60:
        return False, "DONOR_LOW_CONFIDENCE_OR_FROZEN"
    if donor_batch.is_quarantined:
        return False, "BATCH_QUARANTINED"
    if (donor_batch.expiry_date - now.date()).days < 1:
        return False, "BATCH_EXPIRED"
    if require_unreserved:
        if donor_batch.unreserved_base < proposal.quantity_base:
            return False, "INSUFFICIENT_UNRESERVED_BATCH_ATP"
    else:
        if donor_batch.on_hand_base < proposal.quantity_base:
            return False, "INSUFFICIENT_BATCH_ON_HAND"
    # Verify donor ATP reserve above safety stock + horizon demand
    deduct = 0 if require_unreserved else proposal.quantity_base
    other_reserved = max(0, donor_position.reserved_base - deduct)
    avail_after = float(donor_position.on_hand_base - other_reserved - proposal.quantity_base)
    required_reserve = donor_daily_demand * horizon_days + float(donor_safety_stock)
    if avail_after < required_reserve - 1e-6:
        return False, "DONOR_ATP_BELOW_SAFETY_RESERVE"
    return True, None


def submit_for_approval(
    proposal: TransferProposal,
    now: datetime,
) -> TransferProposal:
    """Transition DRAFT -> PENDING_APPROVAL with severity-based TTL (4h Vital / 24h Standard)."""
    if proposal.status is not TransferStatus.DRAFT:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Cannot submit proposal from state {proposal.status.value}.",
        )
    ttl = timedelta(hours=proposal.ven_class.approval_ttl_hours)
    return replace(
        proposal,
        status=TransferStatus.PENDING_APPROVAL,
        expires_at=now + ttl,
    )


def approve_transfer(
    proposal: TransferProposal,
    approver: ActorContext,
    donor_position: StockPosition,
    donor_batch: InventoryBatch,
    donor_daily_demand: float,
    donor_safety_stock: int,
    horizon_days: int,
    data_confidence: float,
    now: datetime,
) -> TransferProposal:
    """Transition PENDING_APPROVAL -> APPROVED (or EXPIRED if invariants fail)."""
    if proposal.status is not TransferStatus.PENDING_APPROVAL:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Cannot approve proposal from state {proposal.status.value}.",
        )
    if approver.role is not Role.REGIONAL_APPROVER:
        raise GovernanceViolation(
            "FORBIDDEN_ROLE",
            "Only REGIONAL_APPROVER may perform standard approval.",
        )
    check_segregation_of_duties(approver, proposal.proposed_by)

    ok, fail_reason = check_hard_transfer_invariants(
        proposal=proposal,
        donor_position=donor_position,
        donor_batch=donor_batch,
        donor_daily_demand=donor_daily_demand,
        donor_safety_stock=donor_safety_stock,
        horizon_days=horizon_days,
        data_confidence=data_confidence,
        now=now,
        require_unreserved=False,
    )
    if not ok:
        return replace(
            proposal,
            status=TransferStatus.EXPIRED,
            break_glass_reason=fail_reason,
        )

    return replace(
        proposal,
        status=TransferStatus.APPROVED,
        approved_by=approver.id,
        expires_at=now + timedelta(hours=proposal.ven_class.approval_ttl_hours),
    )


def approve_break_glass(
    proposal: TransferProposal,
    primary_actor: ActorContext,
    cosigner_actor: ActorContext,
    reason: str,
    donor_position: StockPosition,
    donor_batch: InventoryBatch,
    donor_daily_demand: float,
    donor_safety_stock: int,
    horizon_days: int,
    data_confidence: float,
    now: datetime,
) -> TransferProposal:
    """Break-glass dual-sig override: FACILITY_MANAGER + REGIONAL_APPROVER only (not ADMIN)."""
    if proposal.status is not TransferStatus.PENDING_APPROVAL:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Break-glass requires PENDING_APPROVAL, got {proposal.status.value}.",
        )
    if proposal.ven_class is not VenClass.V:
        raise GovernanceViolation(
            "BREAK_GLASS_VITAL_ONLY",
            "Break-glass override is restricted to Vital (V) medicines.",
        )
    allowed_roles = {Role.FACILITY_MANAGER, Role.REGIONAL_APPROVER}
    if primary_actor.role not in allowed_roles or cosigner_actor.role not in allowed_roles:
        raise GovernanceViolation(
            "BREAK_GLASS_ROLE_FORBIDDEN",
            "Break-glass co-signers must be FACILITY_MANAGER and REGIONAL_APPROVER only.",
        )
    if primary_actor.role == cosigner_actor.role or primary_actor.id == cosigner_actor.id:
        raise GovernanceViolation(
            "BREAK_GLASS_DISTINCT_CO_SIGNER_REQUIRED",
            "Break-glass requires one FACILITY_MANAGER and one distinct REGIONAL_APPROVER.",
        )
    if not reason.strip() or len(reason.strip()) < 10:
        raise GovernanceViolation(
            "BREAK_GLASS_REASON_REQUIRED",
            "Break-glass requires a clinical justification (>= 10 characters).",
        )
    check_segregation_of_duties(primary_actor, proposal.proposed_by)
    check_segregation_of_duties(cosigner_actor, proposal.proposed_by)

    ok, fail_reason = check_hard_transfer_invariants(
        proposal=proposal,
        donor_position=donor_position,
        donor_batch=donor_batch,
        donor_daily_demand=donor_daily_demand,
        donor_safety_stock=donor_safety_stock,
        horizon_days=horizon_days,
        data_confidence=data_confidence,
        now=now,
        require_unreserved=False,
    )
    if not ok:
        return replace(proposal, status=TransferStatus.EXPIRED, break_glass_reason=fail_reason)

    approver_id = (
        primary_actor.id
        if primary_actor.role is Role.REGIONAL_APPROVER
        else cosigner_actor.id
    )
    cosigner_id = (
        cosigner_actor.id
        if primary_actor.role is Role.REGIONAL_APPROVER
        else primary_actor.id
    )
    return replace(
        proposal,
        status=TransferStatus.APPROVED,
        approved_by=approver_id,
        break_glass_cosigner_id=cosigner_id,
        break_glass_reason=reason.strip(),
        is_break_glass=True,
        escalated_at=now + timedelta(hours=24),
    )


def donor_confirm_transfer(proposal: TransferProposal, actor: ActorContext) -> TransferProposal:
    """Donor pharmacist verifies physical batch availability (APPROVED -> DONOR_CONFIRMED)."""
    if proposal.status is not TransferStatus.APPROVED:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Cannot donor-confirm from state {proposal.status.value}.",
        )
    if actor.role is not Role.PHARMACIST or actor.facility_id != proposal.from_facility_id:
        raise GovernanceViolation(
            "FORBIDDEN_SCOPE",
            "Only a PHARMACIST at the donor facility may confirm physical batch.",
        )
    return replace(proposal, status=TransferStatus.DONOR_CONFIRMED)


def dispatch_transfer(
    proposal: TransferProposal,
    actor: ActorContext,
    donor_position: StockPosition,
    donor_batch: InventoryBatch,
    donor_daily_demand: float,
    donor_safety_stock: int,
    horizon_days: int,
    data_confidence: float,
    now: datetime,
) -> TransferProposal:
    """Revalidate hard invariants and dispatch (DONOR_CONFIRMED -> DISPATCHED)."""
    if proposal.status is not TransferStatus.DONOR_CONFIRMED:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Cannot dispatch from state {proposal.status.value}.",
        )
    if actor.role is not Role.FACILITY_MANAGER or actor.facility_id != proposal.from_facility_id:
        raise GovernanceViolation(
            "FORBIDDEN_SCOPE",
            "Only a FACILITY_MANAGER at the donor facility may dispatch.",
        )
    ok, fail_reason = check_hard_transfer_invariants(
        proposal=proposal,
        donor_position=donor_position,
        donor_batch=donor_batch,
        donor_daily_demand=donor_daily_demand,
        donor_safety_stock=donor_safety_stock,
        horizon_days=horizon_days,
        data_confidence=data_confidence,
        now=now,
        require_unreserved=False,
    )
    if not ok:
        return replace(proposal, status=TransferStatus.EXPIRED, break_glass_reason=fail_reason)
    return replace(proposal, status=TransferStatus.DISPATCHED)


def receive_transfer(
    proposal: TransferProposal,
    actor: ActorContext,
    received_qty_base: int,
) -> TransferProposal:
    """Destination pharmacist logs full or partial receipt."""
    if proposal.status is not TransferStatus.DISPATCHED:
        raise GovernanceViolation(
            "INVALID_STATE_TRANSITION",
            f"Cannot receive from state {proposal.status.value}.",
        )
    if actor.role is not Role.PHARMACIST or actor.facility_id != proposal.to_facility_id:
        raise GovernanceViolation(
            "FORBIDDEN_SCOPE",
            "Only a PHARMACIST at the destination facility may confirm receipt.",
        )
    if received_qty_base < 0 or received_qty_base > proposal.quantity_base:
        raise GovernanceViolation(
            "INVALID_RECEIVED_QUANTITY",
            "received_qty_base must be between 0 and quantity_base.",
        )
    next_status = (
        TransferStatus.RECEIVED
        if received_qty_base == proposal.quantity_base
        else TransferStatus.PARTIALLY_RECEIVED
    )
    return replace(proposal, status=next_status, received_qty_base=received_qty_base)
