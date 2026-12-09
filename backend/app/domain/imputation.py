"""Causal availability-corrected censored demand imputation (Erratum #8: no look-ahead)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class DailyDispenseObservation:
    """Single day aggregated dispensing & stock availability record (zero PHI/PII)."""

    dispensed_base: float
    closing_stock_base: float
    open_hours: float = 8.0


@dataclass(frozen=True)
class ImputedSeriesResult:
    """Output of causal censored demand imputation."""

    corrected_daily: tuple[float, ...]
    imputed_indices: tuple[int, ...]
    partial_scaled_indices: tuple[int, ...]
    uncensored_days_count: int


def impute_censored_demand(
    observations: tuple[DailyDispenseObservation, ...],
    tier_peer_daily_prior: float = 1.0,
    ewma_alpha: float = 0.35,
) -> ImputedSeriesResult:
    """Correct partial-day and full zero-stock censoring using strictly causal past windows.

    Note (Erratum #8): Uses strictly causal history [max(0, t-14), t-1] prior to index t
    so backtests and rolling-origin evaluations have zero look-ahead leakage.
    """
    n = len(observations)
    if n == 0:
        return ImputedSeriesResult(
            corrected_daily=(),
            imputed_indices=(),
            partial_scaled_indices=(),
            uncensored_days_count=0,
        )

    raw_dispensed = np.array([max(0.0, o.dispensed_base) for o in observations], dtype=np.float64)
    closing_stock = np.array(
        [max(0.0, o.closing_stock_base) for o in observations], dtype=np.float64
    )
    open_hours = np.array(
        [min(8.0, max(0.0, o.open_hours)) for o in observations], dtype=np.float64
    )

    is_full_stockout = (closing_stock <= 0.0) & (raw_dispensed <= 0.0)
    is_partial_stockout = (open_hours > 0.0) & (open_hours < 8.0) & (~is_full_stockout)
    is_fully_uncensored = (~is_full_stockout) & (open_hours >= 8.0)

    corrected = raw_dispensed.copy()
    imputed_indices: list[int] = []
    partial_scaled_indices: list[int] = []

    for t in range(n):
        prior_uncensored = corrected[:t][is_fully_uncensored[:t]]
        if is_partial_stockout[t]:
            scaled = raw_dispensed[t] * (8.0 / open_hours[t])
            if prior_uncensored.size > 0:
                cap = float(np.percentile(prior_uncensored, 95))
                corrected[t] = min(scaled, max(cap, raw_dispensed[t]))
            else:
                corrected[t] = scaled
            partial_scaled_indices.append(t)
        elif is_full_stockout[t]:
            win_start = max(0, t - 14)
            window_mask = is_fully_uncensored[win_start:t]
            window_vals = corrected[win_start:t][window_mask]
            if window_vals.size > 0:
                weights = (1.0 - ewma_alpha) ** np.arange(window_vals.size - 1, -1, -1)
                weights /= np.sum(weights)
                corrected[t] = float(np.dot(window_vals, weights))
            elif prior_uncensored.size > 0:
                corrected[t] = float(np.median(prior_uncensored))
            else:
                corrected[t] = max(0.0, tier_peer_daily_prior)
            imputed_indices.append(t)

    uncensored_count = int(np.sum(~is_full_stockout))
    return ImputedSeriesResult(
        corrected_daily=tuple(float(v) for v in corrected),
        imputed_indices=tuple(imputed_indices),
        partial_scaled_indices=tuple(partial_scaled_indices),
        uncensored_days_count=uncensored_count,
    )
