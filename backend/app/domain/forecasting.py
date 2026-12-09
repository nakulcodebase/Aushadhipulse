"""Adaptive probabilistic demand forecasting (SBA, TSB, LightGBM, Cold-Start & Drift)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from scipy.stats import nbinom, poisson

from app.domain.imputation import DailyDispenseObservation, impute_censored_demand
from app.domain.ports.forecaster import ForecasterFeatures, QuantileForecasterPort


class DemandQuadrant(StrEnum):
    """Syntetos-Boylan demand classification quadrants."""

    SMOOTH = "SMOOTH"
    ERRATIC = "ERRATIC"
    INTERMITTENT = "INTERMITTENT"
    LUMPY = "LUMPY"
    COLD_START = "COLD_START"


@dataclass(frozen=True)
class ForecastResult:
    """Probabilistic horizon forecast and explainability metadata."""

    quadrant: DemandQuadrant
    algorithm: str
    adi: float
    cv2: float
    daily_p10: float
    daily_p50: float
    daily_p90: float
    daily_std: float
    horizon_days: int
    horizon_p10: float
    horizon_p50: float
    horizon_p90: float
    dos_p10: float
    dos_p50: float
    dos_p90: float
    stockout_probability: float
    attributions: dict[str, float]
    caveats: tuple[str, ...]
    model_version: str


@dataclass(frozen=True)
class DriftMetrics:
    """Rolling forecast evaluation and drift trigger status."""

    wape: float
    mase: float
    bias: float
    baseline_wape: float
    drift_alert: bool
    reason: str | None


def classify_syntetos_boylan(series: np.ndarray) -> tuple[DemandQuadrant, float, float]:
    """Compute ADI and CV^2 and classify via Syntetos-Boylan-Croston (2005) cutoffs."""
    if series.size == 0:
        return DemandQuadrant.COLD_START, float("inf"), 0.0
    non_zero = series[series > 0.0]
    if non_zero.size == 0:
        return DemandQuadrant.INTERMITTENT, float(series.size), 0.0

    adi = float(series.size) / float(non_zero.size)
    mean_nz = float(np.mean(non_zero))
    if mean_nz <= 0.0 or non_zero.size == 1:
        cv2 = 0.0
    else:
        std_nz = float(np.std(non_zero, ddof=0))
        cv2 = (std_nz / mean_nz) ** 2

    if adi < 1.32 and cv2 < 0.49:
        return DemandQuadrant.SMOOTH, adi, cv2
    if adi < 1.32 and cv2 >= 0.49:
        return DemandQuadrant.ERRATIC, adi, cv2
    if adi >= 1.32 and cv2 < 0.49:
        return DemandQuadrant.INTERMITTENT, adi, cv2
    return DemandQuadrant.LUMPY, adi, cv2


def forecast_sba(series: np.ndarray, alpha: float = 0.2) -> tuple[float, float, float]:
    """Syntetos-Boylan Approximation for intermittent demand.

    Returns (daily_rate, smoothed_size, smoothed_interval).
    """
    nz_indices = np.flatnonzero(series > 0.0)
    if nz_indices.size == 0:
        return 0.0, 0.0, float(max(1, series.size))

    z_hat = float(series[nz_indices[0]])
    p_hat = max(1.0, float(nz_indices[0] + 1))
    last_idx = int(nz_indices[0])

    for idx in nz_indices[1:]:
        interval = float(idx - last_idx)
        z_hat = alpha * float(series[idx]) + (1.0 - alpha) * z_hat
        p_hat = alpha * interval + (1.0 - alpha) * p_hat
        last_idx = int(idx)

    # Debiasing factor (1 - alpha / 2)
    rate = (1.0 - alpha / 2.0) * (z_hat / max(1.0, p_hat))
    return max(0.0, rate), z_hat, p_hat


def forecast_tsb(
    series: np.ndarray, alpha_z: float = 0.2, alpha_p: float = 0.2
) -> tuple[float, float, float]:
    """Teunter-Syntetos-Babai method for lumpy demand (updates probability every period)."""
    if series.size == 0:
        return 0.0, 0.0, 0.0
    nz_indices = np.flatnonzero(series > 0.0)
    if nz_indices.size == 0:
        return 0.0, 0.0, 0.0

    z_hat = float(series[nz_indices[0]])
    p_hat = float(nz_indices.size) / float(series.size)

    for val in series:
        occ = 1.0 if val > 0.0 else 0.0
        p_hat = alpha_p * occ + (1.0 - alpha_p) * p_hat
        if val > 0.0:
            z_hat = alpha_z * float(val) + (1.0 - alpha_z) * z_hat

    rate = max(0.0, p_hat * z_hat)
    return rate, z_hat, p_hat


def _horizon_distribution(
    mean_daily: float,
    std_daily: float,
    horizon_days: int,
    available_stock_base: float,
) -> tuple[float, float, float, float]:
    """Compute horizon P10/P50/P90 and P(stockout within H) via NegBin or Poisson."""
    mu_h = max(0.0, mean_daily * horizon_days)
    var_h = max(0.0, (std_daily**2) * horizon_days)

    if mu_h <= 1e-6:
        p_stockout = 1.0 if available_stock_base <= 0.0 else 0.0
        return 0.0, 0.0, 0.0, p_stockout

    thresh = max(0, math.floor(available_stock_base))
    if var_h > mu_h * 1.01:
        r = (mu_h**2) / (var_h - mu_h)
        p = r / (r + mu_h)
        p10 = float(nbinom.ppf(0.10, r, p))
        p50 = float(nbinom.ppf(0.50, r, p))
        p90 = float(nbinom.ppf(0.90, r, p))
        p_stockout = float(1.0 - nbinom.cdf(max(-1, thresh - 1), r, p))
    else:
        p10 = float(poisson.ppf(0.10, mu_h))
        p50 = float(poisson.ppf(0.50, mu_h))
        p90 = float(poisson.ppf(0.90, mu_h))
        p_stockout = float(1.0 - poisson.cdf(max(-1, thresh - 1), mu_h))

    if available_stock_base <= 0.0:
        p_stockout = 1.0
    return p10, p50, p90, min(1.0, max(0.0, p_stockout))


def generate_forecast(
    observations: tuple[DailyDispenseObservation, ...],
    horizon_days: int,
    available_stock_base: float,
    catchment_pop: int,
    tier_peer_rate_per_1k: float,
    ven_weight: float,
    is_cold_chain: bool,
    day_of_week: int = 0,
    outbreak_flag: int = 0,
    quantile_forecaster: QuantileForecasterPort | None = None,
    outbreak_surge_pct: float = 0.0,
) -> ForecastResult:
    """Run causal imputation, quadrant routing, probabilistic distribution, and attributions."""
    tier_prior_daily = max(0.1, tier_peer_rate_per_1k * (max(1, catchment_pop) / 1000.0))
    imputed = impute_censored_demand(observations, tier_peer_daily_prior=tier_prior_daily)
    series = np.array(imputed.corrected_daily, dtype=np.float64)
    surge_mult = max(0.1, 1.0 + outbreak_surge_pct / 100.0)

    caveats: list[str] = []
    if imputed.imputed_indices:
        caveats.append(f"CENSORED_DAYS_IMPUTED:{len(imputed.imputed_indices)}")

    if imputed.uncensored_days_count < 14:
        quadrant = DemandQuadrant.COLD_START
        adi = float(max(1, len(series)))
        cv2 = 0.0
        daily_p50 = tier_prior_daily * surge_mult
        daily_std = max(0.5, daily_p50 * 0.35)
        daily_p10 = max(0.0, daily_p50 - 1.28 * daily_std)
        daily_p90 = daily_p50 + 1.28 * daily_std
        algorithm = "TIER_PEER_COLD_START"
        model_version = "cold-start-prior-v1"
        attributions = {
            "catchment_pop_prior": round(daily_p50, 3),
            "outbreak_surge_adjustment": round(daily_p50 - tier_prior_daily, 3),
        }
        caveats.append("COLD_START_PRIOR")
    else:
        quadrant, adi, cv2 = classify_syntetos_boylan(series)
        lag7 = float(np.mean(series[-7:])) if series.size >= 7 else float(np.mean(series))
        lag14 = float(np.mean(series[-14:])) if series.size >= 14 else float(np.mean(series))
        std7 = float(np.std(series[-7:], ddof=0)) if series.size >= 2 else max(0.25, lag7 * 0.25)

        if quadrant in {DemandQuadrant.SMOOTH, DemandQuadrant.ERRATIC}:
            if quantile_forecaster is not None:
                feats = ForecasterFeatures(
                    lag_7d_uncensored_rate=lag7,
                    lag_14d_uncensored_rate=lag14,
                    rolling_std_7d=std7,
                    day_of_week=day_of_week,
                    outbreak_flag=outbreak_flag,
                    catchment_pop_thousands=max(0.1, catchment_pop / 1000.0),
                    ven_weight=ven_weight,
                    is_cold_chain=1 if is_cold_chain else 0,
                )
                pred = quantile_forecaster.predict(feats)
                daily_p10 = max(0.0, pred.p10_daily * surge_mult)
                daily_p50 = max(0.0, pred.p50_daily * surge_mult)
                daily_p90 = max(daily_p50, pred.p90_daily * surge_mult)
                if quadrant is DemandQuadrant.ERRATIC:
                    # Conformal empirical widening based on recent residuals
                    conformal_q = max(std7 * 1.64, (daily_p90 - daily_p50) * 1.15)
                    daily_p10 = max(0.0, daily_p50 - conformal_q * 0.85)
                    daily_p90 = daily_p50 + conformal_q
                daily_std = max(0.2, (daily_p90 - daily_p10) / 2.56)
                attributions = {k: round(v * surge_mult, 3) for k, v in pred.attributions.items()}
                algorithm = (
                    "LIGHTGBM_QUANTILE"
                    if quadrant is DemandQuadrant.SMOOTH
                    else "LIGHTGBM_CONFORMAL"
                )
                model_version = pred.model_version
            else:
                daily_p50 = max(0.0, lag7 * surge_mult)
                daily_std = max(0.2, std7 * surge_mult)
                daily_p10 = max(0.0, daily_p50 - 1.28 * daily_std)
                daily_p90 = daily_p50 + 1.28 * daily_std
                algorithm = "EWMA_FALLBACK"
                model_version = "ewma-baseline-v1"
                attributions = {
                    "lag_7d_uncensored_rate": round(lag7, 3),
                    "seasonal_outbreak_flag": round(daily_p50 - lag7, 3),
                }
        elif quadrant is DemandQuadrant.INTERMITTENT:
            rate, z_hat, p_hat = forecast_sba(series)
            daily_p50 = rate * surge_mult
            daily_std = max(0.2, float(np.std(series, ddof=0)) * surge_mult)
            daily_p10 = max(0.0, daily_p50 - 1.28 * daily_std)
            daily_p90 = daily_p50 + 1.28 * daily_std
            algorithm = "SBA"
            model_version = "sba-numpy-v1"
            attributions = {
                "non_zero_order_size": round(z_hat, 3),
                "inter_arrival_interval": round(p_hat, 3),
            }
        else:  # LUMPY
            rate, z_hat, p_hat = forecast_tsb(series)
            daily_p50 = rate * surge_mult
            daily_std = max(0.25, float(np.std(series, ddof=0)) * surge_mult)
            daily_p10 = max(0.0, daily_p50 - 1.28 * daily_std)
            daily_p90 = daily_p50 + 1.28 * daily_std
            algorithm = "TSB"
            model_version = "tsb-numpy-v1"
            attributions = {
                "tsb_order_size": round(z_hat, 3),
                "tsb_occurrence_probability": round(p_hat, 4),
            }

    h_p10, h_p50, h_p90, p_stockout = _horizon_distribution(
        daily_p50, daily_std, horizon_days, available_stock_base
    )

    # Days-of-supply uncertainty bounds from P90 (pessimistic) to P10 (optimistic)
    dos_p50 = available_stock_base / max(0.05, daily_p50)
    dos_p10 = available_stock_base / max(0.05, daily_p90)
    dos_p90 = available_stock_base / max(0.05, max(0.1, daily_p10))

    return ForecastResult(
        quadrant=quadrant,
        algorithm=algorithm,
        adi=round(adi, 3),
        cv2=round(cv2, 3),
        daily_p10=round(daily_p10, 3),
        daily_p50=round(daily_p50, 3),
        daily_p90=round(daily_p90, 3),
        daily_std=round(daily_std, 3),
        horizon_days=horizon_days,
        horizon_p10=round(h_p10, 2),
        horizon_p50=round(h_p50, 2),
        horizon_p90=round(h_p90, 2),
        dos_p10=round(dos_p10, 2),
        dos_p50=round(dos_p50, 2),
        dos_p90=round(dos_p90, 2),
        stockout_probability=round(p_stockout, 4),
        attributions=attributions,
        caveats=tuple(caveats),
        model_version=model_version,
    )


def evaluate_drift_metrics(
    realized: np.ndarray,
    predicted_p50: np.ndarray,
    baseline_wape: float,
) -> DriftMetrics:
    """Compute WAPE, MASE, Bias and evaluate drift governance thresholds."""
    if realized.size == 0 or realized.size != predicted_p50.size:
        raise ValueError("realized and predicted_p50 must be non-empty arrays of equal length")

    total_actual = float(np.sum(np.abs(realized)))
    abs_err = float(np.sum(np.abs(realized - predicted_p50)))
    wape = abs_err / max(1e-6, total_actual)
    bias = float(np.sum(predicted_p50 - realized)) / max(1e-6, total_actual)

    naive_mae = (
        float(np.mean(np.abs(np.diff(realized)))) if realized.size > 1 else 1.0
    )
    mase = float(np.mean(np.abs(realized - predicted_p50))) / max(1e-6, naive_mae)

    wape_rel_increase = (wape - baseline_wape) / max(1e-6, baseline_wape)
    reasons: list[str] = []
    if wape_rel_increase > 0.15:
        reasons.append(f"WAPE_INCREASED_{wape_rel_increase * 100:.1f}%")
    if abs(bias) > 0.12:
        reasons.append(f"BIAS_EXCEEDED_{bias * 100:.1f}%")

    return DriftMetrics(
        wape=round(wape, 4),
        mase=round(mase, 4),
        bias=round(bias, 4),
        baseline_wape=round(baseline_wape, 4),
        drift_alert=bool(reasons),
        reason=";".join(reasons) if reasons else None,
    )
