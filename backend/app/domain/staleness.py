"""Stale-data confidence scoring and offline collision quarantine (R3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class StalenessAssessment:
    """Effective stock estimate and data confidence quarantine state."""

    effective_stock_base: float
    confidence: float
    days_since_last_count: float
    outbound_frozen: bool
    quarantine_reason: str | None
    recommended_action: str | None


def compute_effective_stock(
    last_count_base: int,
    receipts_since_count_base: int,
    estimated_demand_since_count: float,
) -> float:
    """Effective stock = LastCount + Receipts - D_hat_since_count (floored at 0)."""
    return max(
        0.0,
        float(last_count_base + receipts_since_count_base) - max(0.0, estimated_demand_since_count),
    )


def assess_staleness(
    last_count_base: int,
    receipts_since_count_base: int,
    estimated_demand_since_count: float,
    last_count_at: datetime | None,
    now: datetime,
    uncensored_history_days: int,
    has_negative_collision: bool,
    confidence_override: float | None = None,
) -> StalenessAssessment:
    """Evaluate stock freshness confidence and trigger quarantine below 0.60 or collision."""
    effective = compute_effective_stock(
        last_count_base, receipts_since_count_base, estimated_demand_since_count
    )
    if last_count_at is None:
        days_stale = 14.0
    else:
        days_stale = max(0.0, (now - last_count_at).total_seconds() / 86400.0)

    if confidence_override is not None:
        confidence = max(0.0, min(1.0, confidence_override))
    else:
        # Confidence decays linearly with staleness and cold-start short history
        staleness_penalty = min(0.65, days_stale * 0.04)
        history_penalty = 0.25 if uncensored_history_days < 14 else 0.0
        collision_penalty = 0.50 if has_negative_collision else 0.0
        confidence = max(
            0.05,
            round(1.0 - staleness_penalty - history_penalty - collision_penalty, 3),
        )

    if has_negative_collision:
        return StalenessAssessment(
            effective_stock_base=0.0,
            confidence=min(confidence, 0.35),
            days_since_last_count=days_stale,
            outbound_frozen=True,
            quarantine_reason="NEGATIVE_STOCK_ANOMALY",
            recommended_action="VERIFY_STOCK_FIRST",
        )

    if confidence < 0.60:
        return StalenessAssessment(
            effective_stock_base=effective,
            confidence=confidence,
            days_since_last_count=days_stale,
            outbound_frozen=True,
            quarantine_reason="STALE_OR_COLD_START_LOW_CONFIDENCE",
            recommended_action="VERIFY_STOCK_FIRST",
        )

    return StalenessAssessment(
        effective_stock_base=effective,
        confidence=confidence,
        days_since_last_count=days_stale,
        outbound_frozen=False,
        quarantine_reason=None,
        recommended_action=None,
    )
