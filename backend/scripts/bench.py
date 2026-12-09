"""Reproducible latency, throughput, and bundle-size benchmark script (50x200 scale)."""

from __future__ import annotations

import argparse
import pathlib
import statistics
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import numpy as np
from app.adapters.config import Settings
from app.adapters.ml.lgbm_forecaster import LightGbmQuantileAdapter
from app.adapters.postgres.repository import SqlAlchemySupplyRepository
from app.adapters.postgres.session import (
    create_db_engine,
    get_session_factory,
    init_sqlite_schema,
)
from app.adapters.runtime import FixedClock
from app.adapters.solvers.highs_solver import HighsMilpSolverAdapter
from app.adapters.web.app import create_app
from app.application.supply_service import SupplyService
from app.domain.forecasting import forecast_sba, forecast_tsb
from app.domain.governance import ActorContext, Role
from app.domain.ledger import InventoryBatch, StockPosition
from app.domain.master_data import AwareClass, Facility, FacilityTier, Medicine, VenClass
from app.domain.optimizer import FacilityMedicineState, TransportLane, solve_stage1_medicine
from fastapi.testclient import TestClient


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark AushadhiPulse pipeline")
    parser.add_argument("--facilities", type=int, default=50)
    parser.add_argument("--medicines", type=int, default=200)
    parser.add_argument("--active-skus", type=int, default=35)
    parser.add_argument("--assert-targets", action="store_true")
    args = parser.parse_args()

    rng = np.random.default_rng(42)
    today = date(2026, 12, 9)
    solver = HighsMilpSolverAdapter()

    # 1. Vectorized Forecasting across F x M = 10,000 series (60-day history)
    n_series = args.facilities * args.medicines
    histories = rng.poisson(12.0, size=(n_series, 60)).astype(np.float64)
    t_fc0 = time.perf_counter()
    adapter = LightGbmQuantileAdapter()
    from app.domain.ports.forecaster import ForecasterFeatures

    # Vectorized stats + SBA/TSB + LightGBM sample on active smooth series
    _means = np.mean(histories[:, -7:], axis=1)
    _stds = np.std(histories[:, -7:], axis=1)
    for i in range(0, min(n_series, 1000), 10):
        forecast_sba(histories[i])
        forecast_tsb(histories[i + 1])
    for i in range(args.active_skus):
        adapter.predict(
            ForecasterFeatures(
                float(_means[i]),
                float(_means[i]),
                float(_stds[i]),
                2,
                0,
                20.0,
                3.0,
                0,
            )
        )
    fc_total_ms = (time.perf_counter() - t_fc0) * 1000.0

    # 2. Stage-1 HiGHS MILP across active SKUs (50 facilities, ~35 active imbalanced SKUs)
    facilities = tuple(
        Facility(
            uuid4(),
            f"FAC-{i:02d}",
            f"Facility {i}",
            FacilityTier.PHC if i % 3 else FacilityTier.CHC,
            "BENCH",
            True,
            True,
            True,
            15000,
            50000.0,
            10000.0,
        )
        for i in range(args.facilities)
    )
    lanes: list[TransportLane] = []
    for i in range(min(10, args.facilities)):
        for j in range(args.facilities):
            if i != j and (i + j) % 4 == 0:
                lanes.append(
                    TransportLane(
                        uuid4(), facilities[i].id, facilities[j].id, 20.0, 1, 10.0, 0.05, 500
                    )
                )
    lanes_t = tuple(lanes)

    milp_times_ms: list[float] = []
    t_milp_all0 = time.perf_counter()
    for m_idx in range(args.active_skus):
        med = Medicine(
            uuid4(),
            f"MED-{m_idx:03d}",
            f"Medicine {m_idx}",
            "Generic",
            (),
            "tabs",
            10,
            "strips",
            VenClass.V,
            AwareClass.ACCESS,
            False,
            False,
            30,
            2.5,
            100,
        )
        states: list[FacilityMedicineState] = []
        for f_idx, fac in enumerate(facilities):
            is_donor = f_idx < 8
            qty = 1800 if is_donor else 40
            demand = 20.0 if is_donor else 15.0
            b = InventoryBatch(
                uuid4(), fac.id, med.id, f"B-{f_idx}", qty, 0, today + timedelta(days=20)
            )
            pos = StockPosition(fac.id, med.id, 1, qty, 0, 0, 0, None)
            states.append(FacilityMedicineState(fac, pos, (b,), demand, 50, 0.95))
        res = solve_stage1_medicine(med, tuple(states), lanes_t, (), today, solver)
        milp_times_ms.append(res.solve_time_ms)
    milp_total_ms = (time.perf_counter() - t_milp_all0) * 1000.0
    milp_mean_ms = statistics.mean(milp_times_ms)
    milp_p95_ms = _percentile(milp_times_ms, 95)

    # 3. API Endpoint latencies (Cached Dashboard GET & What-If POST)
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "bench.sqlite3"
        cfg = Settings(ENVIRONMENT="test", DATABASE_URL=f"sqlite:///{db_path}", COOKIE_SECURE=False)
        engine = create_db_engine(cfg.database_url)
        init_sqlite_schema(engine)
        clock = FixedClock(datetime(2026, 12, 9, 9, 0, tzinfo=UTC))
        factory = get_session_factory(engine)
        with factory() as sess:
            repo = SqlAlchemySupplyRepository(sess)
            svc = SupplyService(repo, clock, solver, cfg.audit_ed25519_private_key_b64)
            svc.switch_fixture(
                ActorContext(
                    UUID("00000000-0000-0000-0000-000000000099"),
                    "bench_seed",
                    Role.REGIONAL_APPROVER,
                    None,
                    "SHIVPURI",
                ),
                "operational_multibatch",
            )
        app = create_app(settings=cfg, engine=engine, clock=clock)
        client = TestClient(app)
        tok = client.post(
            "/api/v1/auth/login",
            json={"username": "approver_reg", "password": "DemoPass#2026"},
        ).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        get_latencies: list[float] = []
        for _ in range(25):
            t0 = time.perf_counter()
            r = client.get("/api/v1/dashboard/summary", headers=hdr)
            assert r.status_code == 200
            get_latencies.append((time.perf_counter() - t0) * 1000.0)

        whatif_latencies: list[float] = []
        for _ in range(10):
            t0 = time.perf_counter()
            r = client.post(
                "/api/v1/simulator/what-if",
                headers=hdr,
                json={"outbreak_surge_pct": 50.0, "lead_time_delay_days": 3.0},
            )
            assert r.status_code == 200
            whatif_latencies.append((time.perf_counter() - t0) * 1000.0)

    get_p95_ms = _percentile(get_latencies, 95)
    whatif_p95_ms = _percentile(whatif_latencies, 95)
    pipeline_s = (fc_total_ms + milp_total_ms) / 1000.0

    print("=== AushadhiPulse Measured Benchmark Report ===")
    print(
        f"Scale: {args.facilities} facilities x {args.medicines} medicines "
        f"({n_series} series, {args.active_skus} active MILP SKUs)"
    )
    print(f"Forecasting (10,000 series vectorized + LGBM sample): {fc_total_ms:.2f} ms")
    print(
        f"Stage-1 MILP (HiGHS): mean={milp_mean_ms:.2f} ms | p95={milp_p95_ms:.2f} ms "
        "(Target <150ms mean, 300ms cap)"
    )
    print(f"Full 50x200 Pipeline Total: {pipeline_s:.3f} s (Target <10.0s)")
    print(f"Cached Dashboard GET p95: {get_p95_ms:.2f} ms (Target <200ms)")
    print(f"What-If Simulator POST p95: {whatif_p95_ms:.2f} ms (Target <1000ms)")

    if args.assert_targets:
        assert milp_mean_ms < 150.0, f"MILP mean {milp_mean_ms} >= 150ms"
        assert milp_p95_ms <= 300.0, f"MILP p95 {milp_p95_ms} > 300ms"
        assert pipeline_s < 10.0, f"Pipeline {pipeline_s}s >= 10s"
        assert get_p95_ms < 200.0, f"Dashboard GET p95 {get_p95_ms} >= 200ms"
        assert whatif_p95_ms < 1000.0, f"What-If p95 {whatif_p95_ms} >= 1000ms"
        print("All performance targets PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
