"""Unified deny-by-default authorize(actor, action, resource) policy gate."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.application.errors import ForbiddenError
from app.domain.governance import ActorContext, Role


class Action(StrEnum):
    """Protected application actions."""

    VIEW_FACILITY_DATA = "VIEW_FACILITY_DATA"
    POST_LEDGER_EVENT = "POST_LEDGER_EVENT"
    RUN_RECOMPUTE = "RUN_RECOMPUTE"
    CREATE_TRANSFER = "CREATE_TRANSFER"
    SUBMIT_TRANSFER = "SUBMIT_TRANSFER"
    STEP_UP_TRANSFER = "STEP_UP_TRANSFER"
    APPROVE_TRANSFER = "APPROVE_TRANSFER"
    BREAK_GLASS_APPROVE = "BREAK_GLASS_APPROVE"
    REJECT_OR_CANCEL_TRANSFER = "REJECT_OR_CANCEL_TRANSFER"
    DONOR_CONFIRM_TRANSFER = "DONOR_CONFIRM_TRANSFER"
    DISPATCH_TRANSFER = "DISPATCH_TRANSFER"
    RECEIVE_TRANSFER = "RECEIVE_TRANSFER"
    VIEW_TRANSFER_DOCUMENT = "VIEW_TRANSFER_DOCUMENT"
    APPROVE_PROCUREMENT = "APPROVE_PROCUREMENT"
    RUN_WHAT_IF = "RUN_WHAT_IF"
    VERIFY_AUDIT = "VERIFY_AUDIT"
    SWITCH_FIXTURE = "SWITCH_FIXTURE"
    DELEGATE_APPROVAL = "DELEGATE_APPROVAL"
    MANAGE_MASTER_DATA = "MANAGE_MASTER_DATA"


@dataclass(frozen=True)
class ResourceContext:
    """Scoped resource metadata evaluated by authorize()."""

    region: str | None = None
    facility_id: UUID | None = None
    from_facility_id: UUID | None = None
    to_facility_id: UUID | None = None


def _same_region(actor: ActorContext, resource: ResourceContext) -> bool:
    return resource.region is None or resource.region == actor.region


def _facility_involved(actor: ActorContext, resource: ResourceContext) -> bool:
    if actor.facility_id is None:
        return False
    return actor.facility_id in {
        resource.facility_id,
        resource.from_facility_id,
        resource.to_facility_id,
    }


def authorize(actor: ActorContext, action: Action, resource: ResourceContext) -> None:
    """Deny-by-default authorization check enforced across all REST endpoints."""
    if not _same_region(actor, resource):
        raise ForbiddenError("REGION_SCOPE_VIOLATION", "Cross-region access denied.")

    role = actor.role

    if action is Action.VIEW_FACILITY_DATA:
        if role in {Role.REGIONAL_APPROVER, Role.AUDITOR, Role.ADMIN}:
            return
        if role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
            # Facility-scoped users may read only their own facility or proposals touching it
            if resource.facility_id is None and resource.from_facility_id is None:
                return
            if _facility_involved(actor, resource):
                return
        raise ForbiddenError("BOLA_FACILITY_DENIED", "Facility scope access denied.")

    if action is Action.POST_LEDGER_EVENT:
        if role in {Role.PHARMACIST, Role.FACILITY_MANAGER} and (
            actor.facility_id is not None and actor.facility_id == resource.facility_id
        ):
            return
        raise ForbiddenError(
            "FORBIDDEN_LEDGER_POST",
            "Only PHARMACIST or FACILITY_MANAGER at the target facility may record stock events.",
        )

    if action in {Action.RUN_RECOMPUTE, Action.CREATE_TRANSFER, Action.SUBMIT_TRANSFER}:
        if role is Role.REGIONAL_APPROVER:
            return
        if role is Role.FACILITY_MANAGER and (
            resource.from_facility_id is None
            or actor.facility_id == resource.from_facility_id
            or actor.facility_id == resource.facility_id
        ):
            return
        raise ForbiddenError(
            "FORBIDDEN_PLANNING_ACTION", f"Role {role.value} cannot {action.value}."
        )

    if action in {Action.STEP_UP_TRANSFER, Action.APPROVE_TRANSFER, Action.APPROVE_PROCUREMENT}:
        if role is Role.REGIONAL_APPROVER:
            return
        raise ForbiddenError(
            "FORBIDDEN_APPROVAL_ROLE",
            "Only REGIONAL_APPROVER may step up or approve proposals (ADMIN excluded).",
        )

    if action is Action.BREAK_GLASS_APPROVE:
        if role in {Role.FACILITY_MANAGER, Role.REGIONAL_APPROVER}:
            return
        raise ForbiddenError(
            "BREAK_GLASS_ROLE_FORBIDDEN",
            "Only FACILITY_MANAGER and REGIONAL_APPROVER may execute break-glass overrides.",
        )

    if action is Action.REJECT_OR_CANCEL_TRANSFER:
        if role is Role.REGIONAL_APPROVER:
            return
        if role is Role.FACILITY_MANAGER and _facility_involved(actor, resource):
            return
        raise ForbiddenError("FORBIDDEN_CANCEL", "Actor cannot reject or cancel this transfer.")

    if action is Action.DONOR_CONFIRM_TRANSFER:
        if role is Role.PHARMACIST and actor.facility_id == resource.from_facility_id:
            return
        raise ForbiddenError(
            "FORBIDDEN_DONOR_CONFIRM",
            "Only a PHARMACIST at the donor facility may confirm physical batch stock.",
        )

    if action is Action.DISPATCH_TRANSFER:
        if role is Role.FACILITY_MANAGER and actor.facility_id == resource.from_facility_id:
            return
        raise ForbiddenError(
            "FORBIDDEN_DISPATCH",
            "Only a FACILITY_MANAGER at the donor facility may dispatch this transfer.",
        )

    if action is Action.RECEIVE_TRANSFER:
        if role is Role.PHARMACIST and actor.facility_id == resource.to_facility_id:
            return
        raise ForbiddenError(
            "FORBIDDEN_RECEIVE",
            "Only a PHARMACIST at the destination facility may receive this shipment.",
        )

    if action is Action.VIEW_TRANSFER_DOCUMENT:
        if role in {Role.REGIONAL_APPROVER, Role.AUDITOR}:
            return
        if role in {Role.PHARMACIST, Role.FACILITY_MANAGER} and _facility_involved(actor, resource):
            return
        raise ForbiddenError("FORBIDDEN_DOCUMENT", "Actor not authorized for transfer gate pass.")

    if action is Action.RUN_WHAT_IF:
        if role in {Role.FACILITY_MANAGER, Role.REGIONAL_APPROVER, Role.AUDITOR}:
            return
        raise ForbiddenError(
            "FORBIDDEN_WHAT_IF", "What-If simulator requires manager/approver/auditor role."
        )

    if action is Action.VERIFY_AUDIT:
        if role in {Role.AUDITOR, Role.ADMIN}:
            return
        raise ForbiddenError(
            "FORBIDDEN_AUDIT_VERIFY", "Audit verification requires AUDITOR or ADMIN."
        )

    if action is Action.SWITCH_FIXTURE:
        if role in {Role.REGIONAL_APPROVER, Role.FACILITY_MANAGER, Role.AUDITOR, Role.ADMIN}:
            return
        raise ForbiddenError("FORBIDDEN_FIXTURE_SWITCH", "Cannot switch active simulation fixture.")

    if action is Action.DELEGATE_APPROVAL:
        if role is Role.REGIONAL_APPROVER:
            return
        raise ForbiddenError("FORBIDDEN_DELEGATION", "Only REGIONAL_APPROVER can set delegation.")

    if action is Action.MANAGE_MASTER_DATA:
        if role is Role.ADMIN:
            return
        raise ForbiddenError("FORBIDDEN_ADMIN", "Only ADMIN may manage master data.")

    raise ForbiddenError("UNKNOWN_ACTION", "Action denied by default policy.")
