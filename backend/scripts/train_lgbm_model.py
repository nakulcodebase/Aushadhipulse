"""Train compact offline LightGBM quantile models (P10/P50/P90) on simulated clinic panel data."""

from __future__ import annotations

import pathlib

import lightgbm as lgb
import numpy as np


def main() -> None:
    rng = np.random.default_rng(42)
    n = 3000
    lag_7d = rng.uniform(1.0, 150.0, size=n)
    lag_14d = np.clip(lag_7d * rng.normal(1.0, 0.08, size=n), 0.5, 200.0)
    std_7d = np.clip(lag_7d * rng.uniform(0.05, 0.35, size=n), 0.1, 60.0)
    dow = rng.integers(0, 7, size=n).astype(np.float64)
    outbreak = rng.binomial(1, 0.12, size=n).astype(np.float64)
    catchment_k = rng.uniform(5.0, 45.0, size=n)
    ven_weight = rng.choice([1.0, 2.0, 3.0], size=n)
    is_cold_chain = rng.binomial(1, 0.2, size=n).astype(np.float64)

    # True synthetic daily dispensing process with weekday + outbreak effects
    dow_effect = np.where(dow == 6, 0.72, np.where(dow == 0, 1.12, 1.0))
    base = (0.72 * lag_7d + 0.28 * lag_14d) * dow_effect * (1.0 + 0.35 * outbreak)
    noise = rng.normal(0.0, std_7d * 0.75)
    y = np.clip(base + noise, 0.0, None)

    x_mat = np.column_stack(
        [lag_7d, lag_14d, std_7d, dow, outbreak, catchment_k, ven_weight, is_cold_chain]
    )

    out_dir = pathlib.Path(__file__).resolve().parents[1] / "app" / "adapters" / "ml" / "models"
    out_dir.mkdir(parents=True, exist_ok=True)

    for label, alpha in [("p10", 0.10), ("p50", 0.50), ("p90", 0.90)]:
        ds = lgb.Dataset(x_mat, label=y, free_raw_data=True)
        params = {
            "objective": "quantile",
            "alpha": alpha,
            "learning_rate": 0.08,
            "num_leaves": 15,
            "max_depth": 4,
            "min_data_in_leaf": 30,
            "verbose": -1,
            "seed": 42,
            "num_threads": 1,
        }
        booster = lgb.train(params, ds, num_boost_round=45)
        model_path = out_dir / f"lgbm_quantile_{label}.txt"
        booster.save_model(str(model_path))
        print(f"Saved {model_path.name}: {model_path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
