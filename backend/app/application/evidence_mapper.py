"""Pure evidence-mapping and materialized risk-summary projection builders."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from app.application.ports import RiskSummaryRow
from app.domain.expiry import FacilityExpirySummary
from app.domain.explanations import (
    AffectedBatchInfo,
    AffectedEntities,
    DataCaveat,
    ExplanationEvidence,
    ExplanationWhy,
    FeatureAttribution,
    QuantifiedImpactRange,
    RecommendedActionInfo,
    render_deterministic_narrative,
)
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import Facility, Medicine
from app.domain.optimizer import CandidateTransfer, FacilityMedicineState


def build_risk_summary_row(
    *,
    fixture_id: str,
    facility: Facility,
    medicine: Medicine,
    pos: StockPosition,
    daily_demand: float,
    safety_stock: int,
    confidence: float,
    fefo: FacilityExpirySummary,
) -> RiskSummaryRow:
    """Compute a materialized read-model row for one (facility, medicine) pair."""
    dos_p50 = round(pos.on_hand_base / max(0.05, daily_demand), 2)
    risk_level = (
        "CRITICAL"
        if dos_p50 < 5.0
        else ("WARNING" if dos_p50 < float(medicine.horizon_days) else "HEALTHY")
    )
    need_h = daily_demand * medicine.horizon_days + float(safety_stock)
    p_stockout = min(0.99, max(0.02, round(1.0 - pos.on_hand_base / max(1.0, need_h), 2)))
    risk_score = round(
        medicine.ven_class.weight * p_stockout * 100.0 + fefo.total_wastage_value_inr * 0.05,
        2,
    )
    evidence_payload = {
        "schema_version": "1.0",
        "why": {
            "primary_driver": (
                "LOW_DOS_STOCKOUT_RISK" if risk_level == "CRITICAL" else "EXPIRY_OR_BUFFER_WATCH"
            ),
            "summary_code": risk_level,
            "feature_attributions": [
                {
                    "feature": "daily_demand_p50",
                    "contribution_units_per_day": daily_demand,
                    "method": "MILP_BASELINE",
                }
            ],
        },
    }
    return RiskSummaryRow(
        fixture_id=fixture_id,
        facility_id=facility.id,
        medicine_id=medicine.id,
        facility_code=facility.code,
        facility_name=facility.name,
        medicine_sku=medicine.sku,
        medicine_name=medicine.name,
        ven_class=medicine.ven_class.value,
        on_hand_base=pos.on_hand_base,
        daily_demand_p50=daily_demand,
        dos_p10=round(dos_p50 * 0.80, 2),
        dos_p50=dos_p50,
        dos_p90=round(dos_p50 * 1.25, 2),
        stockout_probability=p_stockout,
        risk_level=risk_level,
        risk_score=risk_score,
        projected_wastage_units=fefo.total_projected_expired_base,
        projected_wastage_inr=fefo.total_wastage_value_inr,
        confidence=confidence,
        outbound_frozen=pos.outbound_frozen or confidence < 0.60,
        evidence_json=json.dumps(evidence_payload),
    )


def build_transfer_evidence(
    *,
    med: Medicine,
    transfer: CandidateTransfer,
    donor_st: FacilityMedicineState,
    dest_st: FacilityMedicineState,
    batch: InventoryBatch,
    relay_fac: Facility | None,
    today: date,
) -> ExplanationEvidence:
    """Build structured bilingual ExplanationEvidence for a proposed transfer."""
    dos_b = round(dest_st.position.on_hand_base / max(0.05, dest_st.daily_demand), 1)
    dos_a = round(
        (dest_st.position.on_hand_base + transfer.quantity_base) / max(0.05, dest_st.daily_demand),
        1,
    )
    wastage_before = sum(donor_st.projected_expiry_by_batch.values())
    wastage_after = max(0.0, wastage_before - transfer.donor_wastage_saved_units)
    saved_inr = round(transfer.donor_wastage_saved_units * med.unit_cost, 2)
    route_nodes = (
        f"{donor_st.facility.code} -> {relay_fac.code} -> {dest_st.facility.code}"
        if relay_fac
        else f"{donor_st.facility.code} -> {dest_st.facility.code}"
    )
    corridor_str = (
        f"{route_nodes} ({transfer.distance_km:.0f} km, {transfer.transit_days}d transit)"
    )
    return ExplanationEvidence(
        schema_version="1.0",
        why=ExplanationWhy(
            primary_driver=(
                "LEAD_TIME_BREACH_WITH_EXPIRY_RESCUE"
                if transfer.donor_wastage_saved_units > 0
                else "LEAD_TIME_STOCKOUT_MITIGATION"
            ),
            summary_code="OPTIMAL_TWO_STAGE_MILP",
            feature_attributions=(
                FeatureAttribution(
                    "recipient_daily_demand",
                    "MILP",
                    contribution_units_per_day=dest_st.daily_demand,
                ),
                FeatureAttribution(
                    f"donor_batch_{batch.batch_number}_days_to_expiry",
                    "FEFO_SIM",
                    value=(batch.expiry_date - today).days,
                ),
            ),
        ),
        affected_entities=AffectedEntities(
            medicine={
                "id": med.sku,
                "sku": med.sku,
                "name": med.name,
                "ven_class": med.ven_class.value,
            },
            recipient_facility={
                "id": dest_st.facility.code,
                "name": dest_st.facility.name,
            },
            donor_facility={
                "id": donor_st.facility.code,
                "name": donor_st.facility.name,
            },
            relay_facility={"id": relay_fac.code, "name": relay_fac.name} if relay_fac else None,
            batches=(
                AffectedBatchInfo(
                    batch.batch_number, transfer.quantity_base, batch.expiry_date.isoformat()
                ),
            ),
        ),
        recommended_action=RecommendedActionInfo(
            action_type="INTER_FACILITY_TRANSFER",
            quantity_base=transfer.quantity_base,
            quantity_display=med.format_quantity(transfer.quantity_base),
            corridor=corridor_str,
        ),
        quantified_impact_range=QuantifiedImpactRange(
            recipient_dos_before=(round(dos_b * 0.8, 1), round(dos_b * 1.25, 1)),
            recipient_dos_after=(round(dos_a * 0.8, 1), round(dos_a * 1.25, 1)),
            stockout_probability_before=0.94 if dos_b < 5.0 else 0.45,
            stockout_probability_after=0.08,
            donor_wastage_units_before=wastage_before,
            donor_wastage_units_after=wastage_after,
            wastage_value_saved_inr=saved_inr,
        ),
        data_caveats=(),
    )


def render_narrative_from_json(ev_raw: dict[str, Any], lang: str) -> str:
    """Hydrate ExplanationEvidence from persisted JSON and render deterministic summary."""
    if "affected_entities" not in ev_raw:
        return ""
    impact = ev_raw["quantified_impact_range"]
    ev = ExplanationEvidence(
        schema_version=ev_raw["schema_version"],
        why=ExplanationWhy(
            primary_driver=ev_raw["why"]["primary_driver"],
            summary_code=ev_raw["why"]["summary_code"],
            feature_attributions=tuple(
                FeatureAttribution(**fa) for fa in ev_raw["why"]["feature_attributions"]
            ),
        ),
        affected_entities=AffectedEntities(
            medicine=ev_raw["affected_entities"]["medicine"],
            recipient_facility=ev_raw["affected_entities"]["recipient_facility"],
            donor_facility=ev_raw["affected_entities"].get("donor_facility"),
            relay_facility=ev_raw["affected_entities"].get("relay_facility"),
            batches=tuple(AffectedBatchInfo(**b) for b in ev_raw["affected_entities"]["batches"]),
        ),
        recommended_action=RecommendedActionInfo(**ev_raw["recommended_action"]),
        quantified_impact_range=QuantifiedImpactRange(
            recipient_dos_before=(
                float(impact["recipient_dos_before"][0]),
                float(impact["recipient_dos_before"][1]),
            ),
            recipient_dos_after=(
                float(impact["recipient_dos_after"][0]),
                float(impact["recipient_dos_after"][1]),
            ),
            stockout_probability_before=impact["stockout_probability_before"],
            stockout_probability_after=impact["stockout_probability_after"],
            donor_wastage_units_before=impact["donor_wastage_units_before"],
            donor_wastage_units_after=impact["donor_wastage_units_after"],
            wastage_value_saved_inr=impact["wastage_value_saved_inr"],
        ),
        data_caveats=tuple(DataCaveat(**c) for c in ev_raw.get("data_caveats", [])),
    )
    return render_deterministic_narrative(ev, lang)
