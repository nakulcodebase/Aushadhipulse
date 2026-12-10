"""Health, dashboard, intelligence, governance, procurement, audit, and cron routes."""

from __future__ import annotations

import hmac
import json
import os
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.pdf.transfer_pdf import TransferGatePassData, render_transfer_gate_pass_pdf
from app.adapters.postgres.models import UserModel
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.web.deps import (
    AppContainer,
    get_actor,
    get_container,
    get_repo,
    get_supply_service,
)
from app.adapters.web.schemas import (
    ApproveTransferRequest,
    BreakGlassRequest,
    CreateMedicineRequest,
    LedgerEventRequest,
    ReceiveTransferRequest,
    RecomputeRequest,
    UpdatePositionRequest,
    WhatIfRequest,
)
from app.application.authz import Action, ResourceContext, authorize
from app.application.errors import NotFoundError, UnauthorizedError
from app.application.evidence_mapper import render_narrative_from_json
from app.application.supply_service import SupplyService
from app.domain.governance import ActorContext, Role

router = APIRouter(tags=["supply"])


def _sanitized_csv_text(val: str) -> str:
    """Prevent CSV/spreadsheet formula injection on exported text."""
    return f"'{val}" if val and val[0] in ("=", "+", "-", "@") else val


@router.get("/api/health")
def health(container: Annotated[AppContainer, Depends(get_container)]) -> dict[str, Any]:
    """Report application health and non-blocking DB readiness state."""
    db_status = "ready"
    dialect = container.engine.dialect.name
    if dialect == "sqlite" and os.environ.get("VERCEL"):
        db_status = "sqlite_on_vercel"
    else:
        session = container.session_factory()
        try:
            user_count = session.scalar(select(func.count()).select_from(UserModel)) or 0
            if user_count == 0:
                db_status = "empty_unseeded"
        except SQLAlchemyError as exc:
            msg = str(exc).lower()
            db_status = (
                "missing_schema"
                if ("does not exist" in msg or "no such table" in msg or "undefinedtable" in msg)
                else "unreachable"
            )
        finally:
            session.close()
    return {
        "status": "ok",
        "service": "aushadhipulse",
        "db_dialect": dialect,
        "db_status": db_status,
    }


@router.get("/api/v1/facilities")
def list_facilities(
    actor: Annotated[ActorContext, Depends(get_actor)],
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
) -> list[dict[str, Any]]:
    """List facilities within the actor's authorized region and facility scope."""
    authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
    facs = repo.list_facilities()
    if actor.role in {Role.PHARMACIST, Role.FACILITY_MANAGER}:
        facs = tuple(f for f in facs if f.id == actor.facility_id)
    return [
        {
            "id": str(f.id),
            "code": f.code,
            "name": f.name,
            "tier": f.tier.value,
            "region": f.region,
            "has_cold_chain": f.has_cold_chain,
            "is_cold_chain_verified": f.is_cold_chain_verified,
        }
        for f in facs
    ]


@router.get("/api/v1/medicines")
def list_medicines(
    actor: Annotated[ActorContext, Depends(get_actor)],
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
) -> list[dict[str, Any]]:
    """List master medicines for authorized actors."""
    authorize(actor, Action.VIEW_FACILITY_DATA, ResourceContext(region=actor.region))
    return [
        {
            "id": str(m.id),
            "sku": m.sku,
            "name": m.name,
            "base_unit": m.base_unit,
            "ven_class": m.ven_class.value,
            "requires_cold_chain": m.requires_cold_chain,
            "unit_cost": m.unit_cost,
            "moq_base_units": m.moq_base_units,
        }
        for m in repo.list_medicines()
    ]


@router.post("/api/v1/medicines", status_code=201)
def create_medicine(
    body: CreateMedicineRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Create a new medicine SKU with initial facility batch stock and recompute."""
    return svc.create_medicine_with_stock(
        actor,
        sku=body.sku,
        name=_sanitized_csv_text(body.name),
        inn_group=_sanitized_csv_text(body.inn_group),
        base_unit=body.base_unit,
        ven_class=body.ven_class,
        requires_cold_chain=body.requires_cold_chain,
        unit_cost=body.unit_cost,
        moq_base_units=body.moq_base_units,
        facility_id=body.facility_id,
        initial_stock_base=body.initial_stock_base,
        daily_demand=body.daily_demand,
        safety_stock=body.safety_stock,
        batch_number=_sanitized_csv_text(body.batch_number),
        expiry_days=body.expiry_days,
    )


@router.post("/api/v1/fixtures/{fixture_id}/activate")
def activate_fixture(
    fixture_id: str,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Activate one of the dual golden simulation fixtures."""
    return svc.switch_fixture(actor, fixture_id)


@router.get("/api/v1/dashboard/summary")
def dashboard_summary(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    cursor_score: Annotated[float | None, Query()] = None,
    cursor_fac: Annotated[UUID | None, Query()] = None,
    cursor_med: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict[str, Any]:
    """Return keyset-paginated materialized KPI and risk summaries."""
    return svc.get_dashboard_summary(
        actor,
        cursor_score=cursor_score,
        cursor_fac=cursor_fac,
        cursor_med=cursor_med,
        limit=limit,
    )


@router.get("/api/v1/intelligence/stockouts")
def stockouts(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    lang: Annotated[str, Query(pattern="^(en|hi)$")] = "en",
) -> list[dict[str, Any]]:
    """List stockout risk intelligence items with bilingual explanation metadata."""
    return svc.get_stockouts(actor, lang=lang)


@router.get("/api/v1/intelligence/expiries")
def expiries(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> list[dict[str, Any]]:
    """List FEFO batch expiry projections and directives."""
    return svc.get_expiries(actor)


@router.post("/api/v1/intelligence/recompute")
def recompute(
    body: RecomputeRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Recompute FEFO, MILP redistribution, procurement, and read models."""
    return svc.recompute_intelligence(actor, force_full=body.force_full)


@router.post("/api/v1/positions/update")
def update_position(
    body: UpdatePositionRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Update facility stock on-hand, daily demand, and safety stock, then recompute."""
    return svc.update_facility_position(
        actor,
        facility_id=body.facility_id,
        medicine_id=body.medicine_id,
        on_hand_base=body.on_hand_base,
        daily_demand=body.daily_demand,
        safety_stock=body.safety_stock,
        reference_id=_sanitized_csv_text(body.reference_id),
    )


@router.post("/api/v1/ledger/events", status_code=201)
def post_ledger_event(
    body: LedgerEventRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    """Append an idempotent ledger movement event."""
    return svc.record_ledger_event(
        actor,
        facility_id=body.facility_id,
        medicine_id=body.medicine_id,
        batch_id=body.batch_id,
        movement_type=body.movement_type,
        quantity_delta_base=body.quantity_delta_base,
        reference_id=_sanitized_csv_text(body.reference_id),
        idempotency_key=idempotency_key or str(uuid4()),
        client_occurred_at=body.client_occurred_at,
    )


@router.get("/api/v1/transfers")
def list_transfers(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    lang: Annotated[str, Query(pattern="^(en|hi)$")] = "en",
) -> list[dict[str, Any]]:
    """List inter-facility transfer proposals with localized narratives."""
    return svc.list_transfers_view(actor, lang=lang)


@router.post("/api/v1/transfers/{transfer_id}/step-up")
def step_up(
    transfer_id: UUID,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Issue a single-use in-app step-up approval code bound to a transfer proposal."""
    return svc.create_step_up_challenge(actor, transfer_id)


@router.post("/api/v1/transfers/{transfer_id}/approve")
def approve_transfer_route(
    transfer_id: UUID,
    body: ApproveTransferRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Approve a pending transfer after SoD, step-up, and TOCTOU invariant checks."""
    return svc.approve_transfer_action(
        actor,
        transfer_id,
        step_up_code=body.step_up_code,
        webauthn_signature_b64=body.webauthn_signature_b64,
    )


@router.post("/api/v1/transfers/{transfer_id}/break-glass")
def break_glass_route(
    transfer_id: UUID,
    body: BreakGlassRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Execute dual-signature break-glass override (FACILITY_MANAGER + REGIONAL_APPROVER)."""
    return svc.break_glass_approve_action(
        actor,
        transfer_id,
        cosigner_username=body.cosigner_username,
        cosigner_password=body.cosigner_password,
        reason=body.reason,
    )


@router.post("/api/v1/transfers/{transfer_id}/donor-confirm")
def donor_confirm_route(
    transfer_id: UUID,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Record donor pharmacist batch confirmation."""
    return svc.donor_confirm_action(actor, transfer_id)


@router.post("/api/v1/transfers/{transfer_id}/dispatch")
def dispatch_route(
    transfer_id: UUID,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Revalidate hard invariants and dispatch transfer."""
    return svc.dispatch_action(actor, transfer_id)


@router.post("/api/v1/transfers/{transfer_id}/receive")
def receive_route(
    transfer_id: UUID,
    body: ReceiveTransferRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Confirm full or partial shipment receipt at recipient facility."""
    return svc.receive_action(actor, transfer_id, body.received_qty_base)


@router.get("/api/v1/transfers/{transfer_id}/document.pdf")
def transfer_pdf_route(
    transfer_id: UUID,
    actor: Annotated[ActorContext, Depends(get_actor)],
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    container: Annotated[AppContainer, Depends(get_container)],
) -> Response:
    """Render an inline fpdf2 transfer gate-pass PDF for authorized participants."""
    found = repo.get_transfer(transfer_id)
    if found is None:
        raise NotFoundError("TRANSFER_NOT_FOUND", "Transfer proposal not found.")
    prop, ev_json = found
    from_fac = repo.get_facility(prop.from_facility_id)
    to_fac = repo.get_facility(prop.to_facility_id)
    authorize(
        actor,
        Action.VIEW_TRANSFER_DOCUMENT,
        ResourceContext(
            region=from_fac.region if from_fac else None,
            from_facility_id=prop.from_facility_id,
            to_facility_id=prop.to_facility_id,
        ),
    )
    med = repo.get_medicine(prop.medicine_id)
    batch = repo.get_batch(prop.batch_id)
    relay_fac = (
        repo.get_facility(prop.via_relay_facility_id) if prop.via_relay_facility_id else None
    )
    proposer = repo.get_user_by_id(prop.proposed_by)
    approver = repo.get_user_by_id(prop.approved_by) if prop.approved_by else None
    cosigner = (
        repo.get_user_by_id(prop.break_glass_cosigner_id)
        if prop.break_glass_cosigner_id
        else None
    )
    narrative = render_narrative_from_json(json.loads(ev_json) if ev_json else {}, "en")
    pdf_bytes = render_transfer_gate_pass_pdf(
        TransferGatePassData(
            proposal_id=str(prop.id),
            status=prop.status.value,
            medicine_sku=med.sku if med else "",
            medicine_name=med.name if med else "",
            ven_class=prop.ven_class.value,
            from_facility_code=from_fac.code if from_fac else "",
            from_facility_name=from_fac.name if from_fac else "",
            via_relay_code=relay_fac.code if relay_fac else None,
            to_facility_code=to_fac.code if to_fac else "",
            to_facility_name=to_fac.name if to_fac else "",
            batch_number=batch.batch_number if batch else "",
            expiry_date=batch.expiry_date.isoformat() if batch else "",
            quantity_display=med.format_quantity(prop.quantity_base)
            if med
            else str(prop.quantity_base),
            source_stock_version=prop.source_stock_version,
            proposed_by=proposer.username if proposer else str(prop.proposed_by),
            approved_by=approver.username if approver else None,
            is_break_glass=prop.is_break_glass,
            break_glass_cosigner=cosigner.username if cosigner else None,
            narrative_summary=narrative or "Approved inter-facility redistribution.",
            generated_at=container.clock.now().isoformat(),
        )
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="transfer-{prop.id}.pdf"'},
    )


@router.get("/api/v1/procurement")
def list_procurement(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> list[dict[str, Any]]:
    """List transfer-before-buy procurement proposals."""
    return svc.list_procurement_view(actor)


@router.post("/api/v1/procurement/{procurement_id}/approve")
def approve_procurement_route(
    procurement_id: UUID,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Approve a pending procurement proposal after SoD check."""
    return svc.approve_procurement_action(actor, procurement_id)


@router.post("/api/v1/simulator/what-if")
def what_if_route(
    body: WhatIfRequest,
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Run ephemeral counterfactual crisis simulation."""
    return svc.run_what_if(actor, body.outbreak_surge_pct, body.lead_time_delay_days)


@router.get("/api/v1/audit-logs")
def list_audit_logs(
    actor: Annotated[ActorContext, Depends(get_actor)],
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
) -> list[dict[str, Any]]:
    """List hash-chained audit entries for AUDITOR or ADMIN."""
    authorize(actor, Action.VERIFY_AUDIT, ResourceContext(region=actor.region))
    return [
        {
            "sequence_num": r.sequence_num,
            "actor_id": str(r.actor_id) if r.actor_id else None,
            "actor_role": r.actor_role,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": str(r.entity_id),
            "entry_hash": r.entry_hash,
            "created_at": r.created_at.isoformat(),
        }
        for r in repo.list_audit_entries()
    ]


@router.get("/api/v1/audit-logs/verify")
def verify_audit_route(
    actor: Annotated[ActorContext, Depends(get_actor)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
) -> dict[str, Any]:
    """Verify full SHA-256 hash chain and latest Ed25519 checkpoint."""
    return svc.verify_audit_integrity(actor)


def _execute_nightly_cron(
    repo: SqlAlchemySupplyRepository,
    svc: SupplyService,
    container: AppContainer,
    authorization: str | None,
) -> dict[str, Any]:
    expected = f"Bearer {container.settings.cron_secret}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise UnauthorizedError("CRON_UNAUTHORIZED", "Invalid cron bearer token.")
    system_actor = ActorContext(
        id=UUID("00000000-0000-0000-0000-000000000099"),
        username="cron_system",
        role=Role.REGIONAL_APPROVER,
        facility_id=None,
        region="SHIVPURI" if repo.get_active_fixture_id() == "operational_multibatch" else "DIST-1",
    )
    return {"cron": "nightly", **svc.recompute_intelligence(system_actor, force_full=False)}


@router.get("/api/cron/nightly")
def nightly_cron_get(
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    container: Annotated[AppContainer, Depends(get_container)],
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Scheduled Vercel Cron GET entrypoint."""
    return _execute_nightly_cron(repo, svc, container, authorization)


@router.post("/api/cron/nightly")
def nightly_cron_post(
    repo: Annotated[SqlAlchemySupplyRepository, Depends(get_repo)],
    svc: Annotated[SupplyService, Depends(get_supply_service)],
    container: Annotated[AppContainer, Depends(get_container)],
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Manual/webhook POST cron trigger."""
    return _execute_nightly_cron(repo, svc, container, authorization)
