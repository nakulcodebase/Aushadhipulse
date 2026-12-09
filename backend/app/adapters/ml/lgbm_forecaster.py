"""Pre-trained LightGBM quantile inference + TreeSHAP pred_contrib adapter."""

from __future__ import annotations

import pathlib

import lightgbm as lgb
import numpy as np

from app.domain.ports.forecaster import ForecasterFeatures, QuantilePrediction

FEATURE_NAMES = (
    "lag_7d_uncensored_rate",
    "lag_14d_uncensored_rate",
    "rolling_std_7d",
    "day_of_week",
    "outbreak_flag",
    "catchment_pop_thousands",
    "ven_weight",
    "is_cold_chain",
)

DEFAULT_MODELS_DIR = pathlib.Path(__file__).resolve().parent / "models"


class LightGbmQuantileAdapter:
    """Loads pre-trained P10/P50/P90 LightGBM models and computes TreeSHAP attributions."""

    def __init__(
        self,
        models_dir: pathlib.Path = DEFAULT_MODELS_DIR,
        version: str = "lgbm-quantile-v1",
    ) -> None:
        self._version = version
        self._p10 = lgb.Booster(model_file=str(models_dir / "lgbm_quantile_p10.txt"))
        self._p50 = lgb.Booster(model_file=str(models_dir / "lgbm_quantile_p50.txt"))
        self._p90 = lgb.Booster(model_file=str(models_dir / "lgbm_quantile_p90.txt"))

    @property
    def model_version(self) -> str:
        """Return pinned LightGBM model artifact version."""
        return self._version

    def predict(self, features: ForecasterFeatures) -> QuantilePrediction:
        """Run P10/P50/P90 quantile prediction plus exact TreeSHAP contributions."""
        vec = np.array(
            [
                [
                    features.lag_7d_uncensored_rate,
                    features.lag_14d_uncensored_rate,
                    features.rolling_std_7d,
                    float(features.day_of_week),
                    float(features.outbreak_flag),
                    features.catchment_pop_thousands,
                    features.ven_weight,
                    float(features.is_cold_chain),
                ]
            ],
            dtype=np.float64,
        )
        p10 = max(0.0, float(self._p10.predict(vec)[0]))
        p50 = max(p10, float(self._p50.predict(vec)[0]))
        p90 = max(p50, float(self._p90.predict(vec)[0]))

        # TreeSHAP exact attributions via LightGBM built-in pred_contrib=True (no shap pkg)
        contrib_raw = self._p50.predict(vec, pred_contrib=True)[0]
        attributions = {
            name: round(float(contrib_raw[idx]), 4)
            for idx, name in enumerate(FEATURE_NAMES)
        }
        return QuantilePrediction(
            p10_daily=p10,
            p50_daily=p50,
            p90_daily=p90,
            attributions=attributions,
            model_version=self._version,
        )
