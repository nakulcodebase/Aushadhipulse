# ADR-009: Vercel Serverless Deployment Architecture & Blueprint Errata Resolutions

## Status
Accepted

## Context
Deploying AushadhiPulse on Vercel introduces serverless constraints verified against official Vercel documentation (2026):
- Standard Python serverless uncompressed bundle limit: **500 MB** (5 GB Large Functions Beta on Fluid Compute).
- Execution duration (`maxDuration`): **300s** max / **2 GB** memory on Hobby; **800s** (1800s Beta) / **4 GB** on Pro.
- Cron jobs: UTC-only, production deployments only, **15-minute jitter window** on Hobby (1-min on Pro).
- Ephemeral stateless containers: no persistent worker pool, no local SQLite file, no shared in-memory caches/rate limiters, no headless Chromium binaries.

## Decisions & Trade-Offs

| Area | Blueprint v4.2 Original | Vercel Serverless Adaptation | Trade-Off |
| :--- | :--- | :--- | :--- |
| **Deployment Topology** | `docker-compose.yml` (Nginx + FastAPI + Redis + Worker) | `vercel.json` `services`: static Vite SPA (`frontend/`) + FastAPI ASGI (`backend/main.py`) with `/api/:path*` rewrite. Keep `docker-compose.yml` for local dev only. | Zero ops hosting with global CDN; preview deployments do not trigger crons. |
| **Database & Pooling** | Local PG container | Managed serverless PostgreSQL (Neon/Supabase) with pooled `DATABASE_URL` and direct `DIRECT_DATABASE_URL` for Alembic. RLS uses transaction-local `set_config(..., true)` (`SET LOCAL`) and `pg_advisory_xact_lock` for PgBouncer compatibility. Migrations/seeding run from CLI/CI only — never on request path. | Works cleanly with transaction-mode poolers; requires explicit migration step before deploy. |
| **Worker Pool & Cron** | Redis + persistent worker pool | Precomputed `materialized_risk_summaries` in Postgres + bounded on-demand recompute (`< 1s` for 50×200) + Vercel Cron (`0 2 * * *` UTC) at `/api/cron/nightly` secured by `CRON_SECRET`. | Eliminates Redis & idle worker cost; nightly drift checks have Hobby 15-min jitter tolerance. |
| **MILP Solver (`HiGHS` vs `OR-Tools CBC`)** | Google OR-Tools `CBC` | `scipy.optimize.milp` (HiGHS) behind `domain/ports/solver.py`. Since `scipy` is already required for Gamma/NegBin quantiles, reusing HiGHS avoids adding ~100 MB of `ortools` binaries while achieving measured `23.59 ms` mean (`24.84 ms` p95) on 50×200 networks (well under `300 ms` cap). | Saves ~100 MB uncompressed Python bundle size; `SolverPort` keeps CBC trivially swappable if ever needed. |
| **ML & Explainability Bundle** | StatsForecast + LightGBM + SHAP | NumPy SBA/TSB + pre-trained LightGBM quantile boosters (`173 KB` committed) + LightGBM built-in `pred_contrib=True` TreeSHAP (zero `statsforecast`, `numba`, or `shap` packages). | Keeps Python production bundle compact and cold starts fast. |
| **PDF Generation** | Printable PDF | Pure-Python `fpdf2` (~300 KB, zero Chromium/system binaries). | Lightweight serverless execution; Latin-1 normalized gate passes. |
| **Stateless Rate Limiting** | In-memory / Redis limiter | PostgreSQL `rate_limit_buckets` token-bucket table. | Consistent across all serverless containers; adds 1 indexed DB upsert on `/login` and `/what-if`. |
| **Audit Signing Key** | KMS / Ed25519 | `AUDIT_ED25519_PRIVATE_KEY_B64` env var in Vercel dashboard (KMS documented for enterprise prod). | Zero external KMS latency; upgrading to AWS/GCP KMS requires swapping only `sign_checkpoint`. |

## Blueprint Errata Recorded
All 9 blueprint errata (Fixture A `18` units & `25.25` vs `28.75`, Fixture B `B->C 35` tabs, Oxytocin zero expiry-rescue claim, in-app step-up delivery instead of SMS, arrival-adjusted recipient FEFO $T_k = \text{expiry}_b - \text{transit}_a$, Break-Glass `FACILITY_MANAGER + REGIONAL_APPROVER` excluding `ADMIN`, Recovery Key + sync-before-reset for offline DEK, causal `[t-14, t-1]` imputation without look-ahead, and honest built/planned & measured reporting) are implemented and verified in automated tests.
