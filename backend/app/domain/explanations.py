"""Typed ExplanationEvidence schema, deterministic bilingual narrator, and LLM regex gate."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class FeatureAttribution:
    """Single model/domain attribution contributing to a decision."""

    feature: str
    method: str  # "TreeSHAP" | "SBA" | "TSB" | "FEFO_SIM" | "MILP"
    contribution_units_per_day: float | None = None
    value: float | int | None = None


@dataclass(frozen=True)
class ExplanationWhy:
    """Causal driver and attributions."""

    primary_driver: str
    summary_code: str
    feature_attributions: tuple[FeatureAttribution, ...]


@dataclass(frozen=True)
class AffectedBatchInfo:
    """Batch metadata referenced in an explanation."""

    batch_number: str
    allocated_units: int
    expiry_date: str


@dataclass(frozen=True)
class AffectedEntities:
    """Entities impacted by the recommendation."""

    medicine: dict[str, str]
    recipient_facility: dict[str, str]
    donor_facility: dict[str, str] | None
    relay_facility: dict[str, str] | None
    batches: tuple[AffectedBatchInfo, ...]


@dataclass(frozen=True)
class RecommendedActionInfo:
    """Action specification."""

    action_type: str
    quantity_base: int
    quantity_display: str
    corridor: str


@dataclass(frozen=True)
class QuantifiedImpactRange:
    """Uncertainty-aware before/after clinical and financial impact."""

    recipient_dos_before: tuple[float, float]
    recipient_dos_after: tuple[float, float]
    stockout_probability_before: float
    stockout_probability_after: float
    donor_wastage_units_before: float
    donor_wastage_units_after: float
    wastage_value_saved_inr: float


@dataclass(frozen=True)
class DataCaveat:
    """Explicit data caveat or assumption surfaced to decision makers."""

    code: str
    detail: str


@dataclass(frozen=True)
class ExplanationEvidence:
    """Immutable schema-validated explanation payload (blueprint §7.2)."""

    schema_version: str
    why: ExplanationWhy
    affected_entities: AffectedEntities
    recommended_action: RecommendedActionInfo
    quantified_impact_range: QuantifiedImpactRange
    data_caveats: tuple[DataCaveat, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-ready dict."""
        return asdict(self)


def render_deterministic_narrative(evidence: ExplanationEvidence, lang: str = "en") -> str:
    """Render deterministic bilingual (en/hi) narrative strictly from ExplanationEvidence."""
    med_info = evidence.affected_entities.medicine
    med_name = med_info.get("name", med_info.get("sku", ""))
    rec_fac = evidence.affected_entities.recipient_facility.get("name", "")
    donor_fac = (
        evidence.affected_entities.donor_facility.get("name", "")
        if evidence.affected_entities.donor_facility
        else ""
    )
    qty_disp = evidence.recommended_action.quantity_display
    corridor = evidence.recommended_action.corridor
    dos_b = evidence.quantified_impact_range.recipient_dos_before
    dos_a = evidence.quantified_impact_range.recipient_dos_after
    saved = evidence.quantified_impact_range.wastage_value_saved_inr

    if lang == "hi":
        base = (
            f"{med_name} के लिए अनुशंसित कार्रवाई ({evidence.why.primary_driver}): "
            f"{donor_fac} से {rec_fac} तक {qty_disp} ({corridor})। "
            f"अनुमानित स्टॉक अवधि {dos_b[0]:.1f}-{dos_b[1]:.1f} दिन से बढ़कर "
            f"{dos_a[0]:.1f}-{dos_a[1]:.1f} दिन होगी"
        )
        if saved > 0:
            base += f" और ₹{saved:.0f} की एक्सपायरी बर्बादी बचेगी।"
        else:
            base += "।"
        return base

    route_phrase = (
        f"from {donor_fac} to {rec_fac} via {corridor}"
        if donor_fac
        else f"for {rec_fac} ({corridor})"
    )
    base = (
        f"Recommended {evidence.recommended_action.action_type} for {med_name} "
        f"({evidence.why.primary_driver}): move {qty_disp} {route_phrase}. "
        f"Recipient DOS improves from {dos_b[0]:.1f}-{dos_b[1]:.1f}d to "
        f"{dos_a[0]:.1f}-{dos_a[1]:.1f}d"
    )
    if saved > 0:
        base += f", saving ₹{saved:.0f} in projected expiry wastage."
    else:
        base += "."
    return base


_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_CODE_RE = re.compile(r"\b(?:FAC|MED|B)-[A-Z0-9-]+\b")


def verify_llm_narrative(
    narrative: str, evidence: ExplanationEvidence
) -> tuple[bool, tuple[str, ...]]:
    """Verify every numeric token and facility/batch/med code in LLM text exists in evidence."""
    serialized = str(evidence.to_dict())
    allowed_numbers = set(_NUM_RE.findall(serialized))
    # Also allow rounded 1-decimal/0-decimal renderings of evidence floats
    for num_str in list(allowed_numbers):
        try:
            val = float(num_str)
            allowed_numbers.add(f"{val:.1f}")
            allowed_numbers.add(f"{val:.0f}")
        except ValueError:
            pass
    allowed_codes = set(_CODE_RE.findall(serialized))

    mismatches: list[str] = []
    for num in _NUM_RE.findall(narrative):
        if num not in allowed_numbers:
            mismatches.append(num)
    for code in _CODE_RE.findall(narrative):
        if code not in allowed_codes:
            mismatches.append(code)

    return len(mismatches) == 0, tuple(mismatches)
