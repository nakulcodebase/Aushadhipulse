"""Unified deny-by-default authorize(actor, action, resource) policy gate."""

from __future__ import annotations

from collections.abc import Callable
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
    UPDATE_FACILITY_POSITION = "UPDATE_FACILITY_POSITION"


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


def _can_view_facility(actor: ActorContext, resource: ResourceContext) -> bool:
    return (
        resource.facility_id is None and resource.from_facility_id is None
    ) or _facility_involved(actor, resource)


def _matches_target_facility(actor: ActorContext, resource: ResourceContext) -> bool:
    return actor.facility_id is not None and actor.facility_id == resource.facility_id


def _matches_planning_scope(actor: ActorContext, resource: ResourceContext) -> bool:
    return (
        resource.from_facility_id is None
        or actor.facility_id == resource.from_facility_id
        or actor.facility_id == resource.facility_id
    )


def _matches_donor(actor: ActorContext, resource: ResourceContext) -> bool:
    return actor.facility_id == resource.from_facility_id


def _matches_recipient(actor: ActorContext, resource: ResourceContext) -> bool:
    return actor.facility_id == resource.to_facility_id


ScopePredicate = Callable[[ActorContext, ResourceContext], bool]


@dataclass(frozen=True)
class _PolicyRule:
    unscoped_roles: frozenset[Role]
    scoped_checks: tuple[tuple[frozenset[Role], ScopePredicate], ...]
    error_code: str
    error_detail: str


_VIEW_FACILITY_RULE = _PolicyRule(
    unscoped_roles=frozenset({Role.REGIONAL_APPROVER, Role.AUDITOR, Role.ADMIN}),
    scoped_checks=((frozenset({Role.PHARMACIST, Role.FACILITY_MANAGER}), _can_view_facility),),
    error_code="BOLA_FACILITY_DENIED",
    error_detail="Facility scope access denied.",
)

_PLANNING_RULE = _PolicyRule(
    unscoped_roles=frozenset({Role.REGIONAL_APPROVER}),
    scoped_checks=((frozenset({Role.FACILITY_MANAGER}), _matches_planning_scope),),
    error_code="FORBIDDEN_PLANNING_ACTION",
    error_detail="Role cannot execute planning action for this scope.",
)

_APPROVAL_RULE = _PolicyRule(
    unscoped_roles=frozenset({Role.REGIONAL_APPROVER}),
    scoped_checks=(),
    error_code="FORBIDDEN_APPROVAL_ROLE",
    error_detail="Only REGIONAL_APPROVER may step up or approve proposals (ADMIN excluded).",
)

_POLICY_TABLE: dict[Action, _PolicyRule] = {
    Action.VIEW_FACILITY_DATA: _VIEW_FACILITY_RULE,
    Action.POST_LEDGER_EVENT: _PolicyRule(
        unscoped_roles=frozenset(),
        scoped_checks=(
            (frozenset({Role.PHARMACIST, Role.FACILITY_MANAGER}), _matches_target_facility),
        ),
        error_code="FORBIDDEN_LEDGER_POST",
        error_detail=(
            "Only PHARMACIST or FACILITY_MANAGER at the target facility may record stock events."
        ),
    ),
    Action.RUN_RECOMPUTE: _PLANNING_RULE,
    Action.CREATE_TRANSFER: _PLANNING_RULE,
    Action.SUBMIT_TRANSFER: _PLANNING_RULE,
    Action.STEP_UP_TRANSFER: _APPROVAL_RULE,
    Action.APPROVE_TRANSFER: _APPROVAL_RULE,
    Action.APPROVE_PROCUREMENT: _APPROVAL_RULE,
    Action.BREAK_GLASS_APPROVE: _PolicyRule(
        unscoped_roles=frozenset({Role.FACILITY_MANAGER, Role.REGIONAL_APPROVER}),
        scoped_checks=(),
        error_code="BREAK_GLASS_ROLE_FORBIDDEN",
        error_detail=(
            "Only FACILITY_MANAGER and REGIONAL_APPROVER may execute break-glass overrides."
        ),
    ),
    Action.REJECT_OR_CANCEL_TRANSFER: _PolicyRule(
        unscoped_roles=frozenset({Role.REGIONAL_APPROVER}),
        scoped_checks=((frozenset({Role.FACILITY_MANAGER}), _facility_involved),),
        error_code="FORBIDDEN_CANCEL",
        error_detail="Actor cannot reject or cancel this transfer.",
    ),
    Action.DONOR_CONFIRM_TRANSFER: _PolicyRule(
        unscoped_roles=frozenset(),
        scoped_checks=((frozenset({Role.PHARMACIST}), _matches_donor),),
        error_code="FORBIDDEN_DONOR_CONFIRM",
        error_detail="Only a PHARMACIST at the donor facility may confirm physical batch stock.",
    ),
    Action.DISPATCH_TRANSFER: _PolicyRule(
        unscoped_roles=frozenset(),
        scoped_checks=((frozenset({Role.FACILITY_MANAGER}), _matches_donor),),
        error_code="FORBIDDEN_DISPATCH",
        error_detail="Only a FACILITY_MANAGER at the donor facility may dispatch this transfer.",
    ),
    Action.RECEIVE_TRANSFER: _PolicyRule(
        unscoped_roles=frozenset(),
        scoped_checks=((frozenset({Role.PHARMACIST}), _matches_recipient),),
        error_code="FORBIDDEN_RECEIVE",
        error_detail="Only a PHARMACIST at the destination facility may receive this shipment.",
    ),
    Action.VIEW_TRANSFER_DOCUMENT: _PolicyRule(
        unscoped_roles=frozenset({Role.REGIONAL_APPROVER, Role.AUDITOR}),
        scoped_checks=((frozenset({Role.PHARMACIST, Role.FACILITY_MANAGER}), _facility_involved),),
        error_code="FORBIDDEN_DOCUMENT",
        error_detail="Actor not authorized for transfer gate pass.",
    ),
    Action.RUN_WHAT_IF: _PolicyRule(
        unscoped_roles=frozenset({Role.FACILITY_MANAGER, Role.REGIONAL_APPROVER, Role.AUDITOR}),
        scoped_checks=(),
        error_code="FORBIDDEN_WHAT_IF",
        error_detail="What-If simulator requires manager/approver/auditor role.",
    ),
    Action.VERIFY_AUDIT: _PolicyRule(
        unscoped_roles=frozenset({Role.AUDITOR, Role.ADMIN}),
        scoped_checks=(),
        error_code="FORBIDDEN_AUDIT_VERIFY",
        error_detail="Audit verification requires AUDITOR or ADMIN.",
    ),
    Action.SWITCH_FIXTURE: _PolicyRule(
        unscoped_roles=frozenset(
            {Role.REGIONAL_APPROVER, Role.FACILITY_MANAGER, Role.AUDITOR, Role.ADMIN}
        ),
        scoped_checks=(),
        error_code="FORBIDDEN_FIXTURE_SWITCH",
        error_detail="Cannot switch active simulation fixture.",
    ),
    Action.DELEGATE_APPROVAL: _PolicyRule(
        unscoped_roles=frozenset({Role.REGIONAL_APPROVER}),
        scoped_checks=(),
        error_code="FORBIDDEN_DELEGATION",
        error_detail="Only REGIONAL_APPROVER can set delegation.",
    ),
    Action.MANAGE_MASTER_DATA: _PolicyRule(
        unscoped_roles=frozenset({Role.ADMIN}),
        scoped_checks=(),
        error_code="FORBIDDEN_ADMIN",
        error_detail="Only ADMIN may manage master data.",
    ),
    Action.UPDATE_FACILITY_POSITION: _PolicyRule(
        unscoped_roles=frozenset({Role.REGIONAL_APPROVER, Role.ADMIN}),
        scoped_checks=(
            (frozenset({Role.PHARMACIST, Role.FACILITY_MANAGER}), _matches_target_facility),
        ),
        error_code="FORBIDDEN_POSITION_UPDATE",
        error_detail=(
            "Only REGIONAL_APPROVER, ADMIN, or target facility staff may update positions."
        ),
    ),
}


def authorize(actor: ActorContext, action: Action, resource: ResourceContext) -> None:
    """Deny-by-default table-driven authorization check across all REST endpoints."""
    if not _same_region(actor, resource):
        raise ForbiddenError("REGION_SCOPE_VIOLATION", "Cross-region access denied.")

    rule = _POLICY_TABLE.get(action)
    if rule is None:
        raise ForbiddenError("UNKNOWN_ACTION", "Action denied by default policy.")

    if actor.role in rule.unscoped_roles:
        return
    if any(actor.role in roles and pred(actor, resource) for roles, pred in rule.scoped_checks):
        return
    raise ForbiddenError(rule.error_code, rule.error_detail)
