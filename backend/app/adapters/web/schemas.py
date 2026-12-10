"""Strict Pydantic v2 request/response schemas with input validation."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain.ledger import MovementType


class LoginRequest(BaseModel):
    """Username/password login payload."""

    username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)


class DelegationRequest(BaseModel):
    """Out-of-office delegation update."""

    delegate_to_username: str | None = Field(
        default=None, min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$"
    )


class LedgerEventRequest(BaseModel):
    """Append-only stock event payload."""

    facility_id: UUID
    medicine_id: UUID
    batch_id: UUID | None = None
    movement_type: MovementType
    quantity_delta_base: int = Field(ge=-1_000_000, le=1_000_000)
    reference_id: str = Field(min_length=1, max_length=120)
    client_occurred_at: datetime


class ApproveTransferRequest(BaseModel):
    """Proposal-bound step-up approval payload."""

    step_up_code: str | None = Field(default=None, min_length=4, max_length=32)
    webauthn_signature_b64: str | None = Field(default=None, min_length=16, max_length=512)


class BreakGlassRequest(BaseModel):
    """Dual-signature break-glass override payload."""

    cosigner_username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    cosigner_password: str = Field(min_length=6, max_length=128)
    reason: str = Field(min_length=10, max_length=400)


class ReceiveTransferRequest(BaseModel):
    """Full or partial shipment receipt."""

    received_qty_base: int = Field(ge=0, le=1_000_000)


class WhatIfRequest(BaseModel):
    """Interactive counterfactual stress-test request."""

    outbreak_surge_pct: float = Field(default=0.0, ge=-50.0, le=300.0)
    lead_time_delay_days: float = Field(default=0.0, ge=-3.0, le=30.0)


class RecomputeRequest(BaseModel):
    """On-demand intelligence recompute options."""

    force_full: bool = False


class UpdatePositionRequest(BaseModel):
    """Manual facility-medicine stock and requirement update payload."""

    facility_id: UUID
    medicine_id: UUID
    on_hand_base: int = Field(ge=0, le=1_000_000)
    daily_demand: float = Field(ge=0.1, le=100_000.0)
    safety_stock: int = Field(ge=0, le=500_000)
    reference_id: str = Field(default="MANUAL_POSITION_UPDATE", min_length=1, max_length=120)


class CreateMedicineRequest(BaseModel):
    """Create a new medicine SKU and seed opening batch stock at a facility."""

    sku: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=140)
    inn_group: str = Field(default="General", min_length=2, max_length=120)
    base_unit: str = Field(default="tablets", min_length=1, max_length=32)
    ven_class: Literal["V", "E", "N"] = "E"
    requires_cold_chain: bool = False
    unit_cost: float = Field(default=5.0, gt=0.0, le=1_000_000.0)
    moq_base_units: int = Field(default=10, ge=1, le=100_000)
    facility_id: UUID
    initial_stock_base: int = Field(ge=0, le=1_000_000)
    daily_demand: float = Field(ge=0.1, le=100_000.0)
    safety_stock: int = Field(ge=0, le=500_000)
    batch_number: str = Field(default="INIT-BATCH-01", min_length=2, max_length=64)
    expiry_days: int = Field(default=180, ge=7, le=3650)


class FixtureSwitchResponse(BaseModel):
    """Response after switching active fixture."""

    fixture_id: Literal["problem_statement_xyz", "operational_multibatch"]
    summary_rows: int
    transfers_created: int
    procurement_created: int
