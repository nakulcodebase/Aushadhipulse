"""Quantile forecaster port decoupling domain forecasting from LightGBM runtime."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ForecasterFeatures:
    """Feature vector for global panel quantile forecasting."""

    lag_7d_uncensored_rate: float
    lag_14d_uncensored_rate: float
    rolling_std_7d: float
    day_of_week: int
    outbreak_flag: int
    catchment_pop_thousands: float
    ven_weight: float
    is_cold_chain: int


@dataclass(frozen=True)
class QuantilePrediction:
    """Quantile forecast plus exact feature attributions."""

    p10_daily: float
    p50_daily: float
    p90_daily: float
    attributions: dict[str, float]
    model_version: str


class QuantileForecasterPort(Protocol):
    """Port for pre-trained global quantile forecaster with TreeSHAP attributions."""

    @property
    def model_version(self) -> str:
        """Return model artifact identifier."""
        ...

    def predict(self, features: ForecasterFeatures) -> QuantilePrediction:
        """Return P10/P50/P90 daily demand rates and TreeSHAP feature contributions."""
        ...
