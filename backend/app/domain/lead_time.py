"""Empirical supplier lead-time estimation and Normal/Gamma safety stock calculation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from scipy.stats import gamma as gamma_dist

from app.domain.master_data import VenClass


@dataclass(frozen=True)
class PurchaseOrderHistory:
    """Historical supplier lead-time observation."""

    supplier_id: str
    region: str
    ordered_at: datetime
    received_at: datetime

    @property
    def lead_time_days(self) -> float:
        """Elapsed days from order placement to receipt."""
        delta = (self.received_at - self.ordered_at).total_seconds() / 86400.0
        return max(0.5, delta)


@dataclass(frozen=True)
class LeadTimeStats:
    """Empirical lead-time mean and variance."""

    mean_days: float
    variance_days: float
    sample_count: int

    @property
    def std_days(self) -> float:
        """Lead-time standard deviation in days."""
        return math.sqrt(max(0.0, self.variance_days))

    @property
    def coefficient_of_variation(self) -> float:
        """Lead-time CV = sigma_L / mean_L."""
        if self.mean_days <= 0.0:
            return 0.0
        return self.std_days / self.mean_days


def estimate_lead_time_stats(
    records: tuple[PurchaseOrderHistory, ...],
    default_mean_days: float = 7.0,
    default_std_days: float = 1.5,
) -> LeadTimeStats:
    """Estimate empirical lead-time mean and sample variance with safe cold-start defaults."""
    if not records:
        return LeadTimeStats(
            mean_days=default_mean_days,
            variance_days=default_std_days**2,
            sample_count=0,
        )
    durations = np.array([r.lead_time_days for r in records], dtype=np.float64)
    mean_l = float(np.mean(durations))
    var_l = float(np.var(durations, ddof=1)) if len(durations) > 1 else default_std_days**2
    return LeadTimeStats(mean_days=mean_l, variance_days=var_l, sample_count=len(durations))


def compute_safety_stock(
    mean_daily_demand: float,
    daily_demand_std: float,
    lead_time: LeadTimeStats,
    ven_class: VenClass,
) -> int:
    """Compute safety stock via Normal formula or Gamma quantile when CV_L > 0.5."""
    mean_d = max(0.0, mean_daily_demand)
    var_d = max(0.0, daily_demand_std) ** 2
    mean_l = max(0.0, lead_time.mean_days)
    var_l = max(0.0, lead_time.variance_days)

    if mean_d <= 0.0 or mean_l <= 0.0:
        return 0

    mu_ltd = mean_l * mean_d
    var_ltd = mean_l * var_d + (mean_d**2) * var_l
    if var_ltd <= 0.0:
        return 0

    if lead_time.coefficient_of_variation > 0.5:
        shape = (mu_ltd**2) / var_ltd
        scale = var_ltd / mu_ltd
        q_val = float(gamma_dist.ppf(ven_class.service_level, a=shape, scale=scale))
        return max(0, math.ceil(q_val - mu_ltd))

    ss_raw = ven_class.z_score * math.sqrt(var_ltd)
    return max(0, math.ceil(ss_raw))
