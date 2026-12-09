# AushadhiPulse — Last-Mile Medicine Supply Intelligence Platform

AushadhiPulse is a human-in-the-loop medicine supply intelligence platform built on **simulated data only** (zero patient PHI/PII). It predicts stockouts under censored and intermittent demand, simulates batch-level FEFO expiry risk, optimizes 1-hop and 2-hop Vital medicine redistribution via two-stage MILP, generates transfer-before-buy knapsack procurement plans, and explains every recommendation with grounded model/domain evidence.

## Architecture Overview

- **Hexagonal Domain Core (`backend/app/domain/`)**: Pure Python + NumPy/SciPy math with zero framework, database, wall-clock, or unseeded random imports (enforced by `import-linter`). Injects `Clock`, `RngPort`, `SolverPort`, and `QuantileForecasterPort`. Phase-2 SMS/Voice/IoT channels exist strictly as port protocols in [channels.py](file:///home/brics/Documents/programming%20projects/hackathon1/backend/app/domain/ports/channels.py).
- **Application Layer (`backend/app/application/`)**: Unified deny-by-default `authorize(actor, action, resource)` gate, Argon2id + lockout, 15-minute JWTs + rotating `httpOnly` refresh families, proposal-bound WebAuthn / in-app single-use step-up, SoD enforcement across delegation, Break-Glass (`FACILITY_MANAGER` + `REGIONAL_APPROVER` only), and SHA-256 + Ed25519 hash-chained audit logs.
- **Adapters (`backend/app/adapters/`)**: FastAPI ASGI API (`backend/main.py`), SQLAlchemy 2.0 + Alembic migrations with PostgreSQL Row-Level Security (`SET LOCAL` compatible with transaction pooling), HiGHS MILP (`scipy.optimize.milp`), pre-trained LightGBM quantile inference (`pred_contrib=True` TreeSHAP), and pure-Python `fpdf2` Transfer Gate Pass PDFs.
- **Frontend (`frontend/`)**: React 18 + strict TypeScript + Vite SPA with route-level `React.lazy` splitting, WCAG 2.2 AA compliance (Light/Dark/Forced-Colors, `en`/`hi` switching, chart $\leftrightarrow$ data-table parity, `320px` reflow), and AES-256-GCM DEK/KEK encrypted IndexedDB offline queue with 256-bit Recovery Key protection.

## Dual Switchable Fixtures

1. **Fixture A (`problem_statement_xyz`)**: Literal `5/100/20 · 80/10/15 · 20/15/120` scenario (applying Erratum #1: `18` units `B -> A`, DOS `4.0d -> 18.4d`, weighted wastage `25.25` vs `28.75`, `C` excluded with `ATP = -2.5`).
2. **Fixture B (`operational_multibatch`)**: 5-facility multi-batch FEFO, cold-chain guardrail (`FAC-C` blocked), cold-start clinic (`FAC-D` quarantined), 2-hop Vital Oxytocin relay (`FAC-B -> FAC-A -> FAC-E`, `30` ampoules), `FAC-B -> FAC-A (700)` + `FAC-B -> FAC-C (35)`, and transfer-before-buy procurement (`FAC-A` orders `1,000` instead of `2,000` tabs, saving `₹2,500`).

## Local Development Setup

```bash
# 1. Configure local environment (never commit .env)
cp .env.example .env

# 2. Install backend (Python 3.12 via uv) & frontend (Node) dependencies
make setup

# 3. Start local PostgreSQL via docker-compose (optional; SQLite works for unit/demo dev)
docker compose up -d postgres

# 4. Run Alembic migrations and seed simulated Fixture B data (explicit CLI; never on request path)
cd backend
.venv/bin/alembic upgrade head
.venv/bin/python scripts/seed.py --fixture operational_multibatch

# 5. Start backend API (port 8000) & frontend Vite dev server (port 5173)
make dev
# In another terminal:
cd frontend && npm run dev
```

Demo accounts (obviously fake dev/demo-only credentials, password `DemoPass#2026`):
- `approver_reg` (`REGIONAL_APPROVER`)
- `manager_b` / `manager_a` (`FACILITY_MANAGER`)
- `pharmacist_b` / `pharmacist_a` / `pharmacist_c` (`PHARMACIST`)
- `auditor_1` (`AUDITOR`)
- `admin_1` (`ADMIN`)

## Vercel Serverless Deployment

This project is architected for **Vercel** ([vercel.json](file:///home/brics/Documents/programming%20projects/hackathon1/vercel.json) & [ADR-009](file:///home/brics/Documents/programming%20projects/hackathon1/docs/adr/ADR-009-vercel-deployment.md)):
1. Provision a managed serverless PostgreSQL database (e.g., Neon or Supabase via Vercel Marketplace).
2. Set all required environment variables in the Vercel Dashboard (matching [.env.example](file:///home/brics/Documents/programming%20projects/hackathon1/.env.example)): `ENVIRONMENT=production`, `DATABASE_URL` (pooled), `DIRECT_DATABASE_URL`, `JWT_SECRET_KEY`, `CSRF_SECRET`, `AUDIT_ED25519_PRIVATE_KEY_B64`, `CRON_SECRET`, `CORS_ALLOWED_ORIGINS`, `COOKIE_SECURE=true`.
3. Run migrations & initial seed from CI or local CLI using `DIRECT_DATABASE_URL` (**never on request path**):
   ```bash
   cd backend && alembic upgrade head && python scripts/seed.py --fixture operational_multibatch
   ```
4. Deploy with `vercel --prod`. `vercel.json` builds `frontend/` via Vite CDN, exposes `backend/main.py` at `/api/:path*` (configured via Vercel Services; Hobby Fluid Compute defaults to 300s max duration), and runs nightly recompute via HTTP `GET` at `/api/cron/nightly` (`0 2 * * *` UTC).

## Verification & Measured Metrics

Run all quality, security, accessibility, and benchmark gates:
```bash
make lint arch-check typecheck sec-scan test a11y-ci bench simulate
```

Measured outputs on this codebase:
- **Tests & Coverage (`make test`)**: 33/33 passed (isolated SQLite unit/contract/E2E suite; PostgreSQL RLS/advisory-lock DDL verified via migration inspection & CI Postgres job), **89.87% domain coverage** (`>= 85%` gate).
- **Benchmarks (`scripts/bench.py --facilities 50 --medicines 200 --assert-targets`)**:
  - Vectorized 10,000-series forecasting + LightGBM sample: **40.47 ms**
  - Stage-1 HiGHS MILP (35 active SKUs across 50 facilities): **23.59 ms mean**, **24.84 ms p95** (Target: `< 150 ms` mean, `300 ms` cap)
  - Full 50×200 pipeline: **0.910 s** (Target: `< 10.0 s`)
  - Cached Dashboard GET p95: **4.70 ms** (Target: `< 200 ms`)
  - Stateless What-If POST p95: **23.11 ms** (Target: `< 1,000 ms`)
- **Frontend Bundle (`vite build`)**: Initial JS (`index.js` + `react-vendor.js`) = **62.40 KB gzipped** (`< 180 KB` target); lazy-loaded Recharts chunk = **100.96 KB gzipped**.
- **Held-Out Cox/Hawkes Simulation (`scripts/simulate.py --seeds 10`, 12×10×90d)**:
  - `baseline_rop`: `2.93%` stockout rate | `12,000.0` expired | `0.0` transfers | `86,545.0` procured
  - `forecast_only`: `0.87%` stockout rate | `12,000.0` expired | `0.0` transfers | `92,085.0` procured
  - `transfer_only`: `4.58%` stockout rate | `8,370.3` expired | `16,955.8` transfers | `80,460.0` procured
  - `full_system`: `2.66%` stockout rate | `8,264.6` expired | `18,237.0` transfers | `85,540.0` procured
  - District-wide epidemic failure mode: `transfers = 0` (donor cascade prevented).
- **Accessibility (`scripts/contrast.py --check` + Playwright `@axe-core/playwright`)**: All 14 theme pairs pass W3C AA (`6.38:1`–`18.00:1`); `0` axe-core violations in Light/Dark themes and `320px` reflow.
