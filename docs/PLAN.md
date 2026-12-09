# AushadhiPulse — Phased Implementation Plan

**Execution Strategy:** Demo-Critical Path First → `BUILT` Security/Sim/PWA Capabilities → `PHASE-2` Port Contracts → Benchmarks, Audits & Vercel Packaging.  
**Verification Rule:** Every milestone ends with `ruff`, `mypy --strict`, `import-linter` (once backend exists), and tests passing before proceeding.

---

## Milestone 0: Repository Hygiene, Tooling & Skeleton
- Initialize `.gitignore` **first** (`.env`, `.env.*` except `.env.example`, keys, DBs, venvs, caches, build artifacts).
- Create `.env.example` (placeholder keys only, zero secrets), `Makefile`, `.pre-commit-config.yaml`, `docker-compose.yml` (local dev only), and `backend/pyproject.toml` (`ruff`, `mypy --strict`, `import-linter`, `pytest`, `bandit`).
- Initialize Python 3.12 virtual environment via `uv` and install core dependencies; measure `scipy` (HiGHS) vs `ortools` (CBC) wheel sizes.
- Initialize `git` repository and make initial clean commit.
- **Exit Gate:** `git check-ignore -v .env`, `ruff check`, `mypy --strict`, `lint-imports` pass on starter skeleton.

## Milestone 1: Pure Domain Core — Ledger, Staleness, Forecasting & FEFO (`DEMO-CRITICAL`)
- Define injected pure ports (`domain/ports/clock.py`, `domain/ports/rng.py`, `domain/ports/solver.py`, `domain/ports/channels.py` for Phase-2).
- Implement `domain/master_data.py` & `domain/lead_time.py` (VEN weights/z-scores, Gamma fallback when $\sigma_L/\bar{L} > 0.5$, UoM/pack conversions).
- Implement `domain/ledger.py` (append-only events, dual timestamps, `on_hand`, `reserved`, `in_transit`, `quarantined`, `ATP`, monotonic `stock_version`).
- Implement `domain/staleness.py` (effective stock, confidence `< 0.60` & negative-collision quarantine, `VERIFY_STOCK_FIRST`).
- Implement `domain/imputation.py` & `domain/forecasting.py` (causal `[t-14, t-1]` partial/zero-stock imputation, Syntetos-Boylan `ADI=1.32`/`CV²=0.49`, NumPy SBA & TSB, cold-start tier median, Negative Binomial `P10–P90` & stockout probability).
- Train & commit compact LightGBM quantile model (`P10`/`P50`/`P90`) + `pred_contrib=True` TreeSHAP adapter in `adapters/ml/` (zero `shap`/`statsforecast` deps).
- Implement `domain/expiry.py` (batch FEFO depletion over 7d/14d/60d, wastage valuation, rescue/dispense/return directives).
- **Exit Gate:** Unit + Hypothesis property tests (`test_ledger_conserves_stock`, `test_sba_tsb_cutoffs`, `test_causal_imputation_no_lookahead`, `test_fefo_wastage_matches_fixture`), `mypy --strict`, `import-linter`.

## Milestone 2: Two-Stage MILP Optimizer, Knapsack Procurement & Explanations (`DEMO-CRITICAL`)
- Benchmark `scipy.optimize.milp` (HiGHS) vs `ortools` (CBC) on bundle size & solve time; select optimal solver behind `SolverPort` and log decision for ADR-009.
- Implement `domain/optimizer.py` (Stage 1 MILP: donor `ATP` preservation, asymmetric $\pi_{\text{rec\_exp}} = 1.5\pi_{\text{exp}}$, arrival-adjusted recipient FEFO guard $T_k = \text{expiry}_b - \text{transit}_a$, 2-hop `Vital` relay corridors, cold-chain/controlled/confidence masks, `300 ms` cap + greedy ATP fallback; Stage 2 vehicle bin-packing + up to 2 dual-penalty re-solve iterations).
- Implement `domain/procurement.py` (transfer-before-buy net deficit, MOQ & shelf-life caps, bounded knapsack within ring-fenced budgets).
- Implement `domain/explanations.py` & `domain/what_if.py` (`ExplanationEvidence` JSON schema, deterministic `en`/`hi` narrator, strict numeric/entity regex LLM verification gate, counterfactual What-If engine).
- Author golden fixtures `backend/app/fixtures/problem_statement_xyz.json` (Fixture A) and `backend/app/fixtures/operational_multibatch.json` (Fixture B) incorporating Errata 1, 2, 3, and 5.
- **Exit Gate:** Golden tests pass for **both** Fixture A (`18` units `B → A`, `18.4d`, weighted wastage `25.25 < 28.75`, `C` excluded; `Y`: `A→B 8`, `A→C 6`; `Z`: `C→B 20`, `C→A 15`) and Fixture B (`X`: `B→A 700`, `B→C 35`, `A` procures `1000`; `Y`: `A→B 6`, `A→C` blocked; `W`: 2-hop `B→A→E 30` without near-expiry rescue claim; negative guardrails). Hypothesis tests for donor never below SS and stock conservation pass.

## Milestone 3: State Machine, Security, Audit Chain & Database Persistence (`DEMO-CRITICAL` + `BUILT`)
- Implement `domain/governance.py` (10-state TOCTOU transfer lifecycle, 4h/24h TTLs, hard-invariant revalidation, SoD `actor.id != proposed_by` after delegation resolution, break-glass `FACILITY_MANAGER + REGIONAL_APPROVER` only — excluding `ADMIN`).
- Implement SQLAlchemy 2.0 models + Alembic migrations (`0001_initial_schema.py` including PostgreSQL RLS `SET LOCAL` policies, `REVOKE UPDATE, DELETE ON audit_logs`, `pg_advisory_xact_lock`, keyset indexes, SQLite unit-test triggers).
- Implement `application/` services (`authorize(actor, action, resource)` deny-by-default gate, Argon2id + 5-attempt lockout, 15m JWT + rotating `httpOnly` refresh family with reuse revocation, proposal-bound WebAuthn + in-app/email single-use step-up, break-glass override, SHA-256 + Ed25519 signed audit chain, DB-backed token-bucket rate limits, materialized summary refresh, RFC 9457 Problem Details handler).
- Implement pure-Python `fpdf2` transfer gate pass PDF (`GET /api/v1/transfers/{id}/document.pdf`) and FastAPI routers under `/api/v1` + `/api/cron/nightly` Vercel Cron handler.
- **Exit Gate:** BOLA role × facility × endpoint test matrix, SoD + delegation tests, break-glass tests (including rejecting `ADMIN`), audit tamper detection test, Schemathesis OpenAPI fuzzing, and 5-minute demo API flow test all pass.

## Milestone 4: Accessible Bilingual React SPA & Encrypted Offline PWA (`DEMO-CRITICAL` + `BUILT`)
- Scaffold `frontend/` with React 18, TypeScript strict, Vite, route-level `React.lazy` code splitting (`< 180 KB` initial gzipped JS target), and Recharts (lazy-loaded).
- Implement W3C-verified Light/Dark/Forced-Colors CSS design system (`backend/scripts/contrast.py` verifying every token pair) and bilingual `en`/`hi` dictionary (`<html lang="en|hi">`).
- Implement the 3 Role-Based Views:
  1. **Frontline Stock & Receiving (`PHARMACIST`)**: 48px primary actions, manual batch/qty entry, WebCrypto AES-256-GCM DEK/KEK encrypted IndexedDB offline queue with 30-min idle lock, Recovery Key backup, and sync-before-reset guard.
  2. **District & Regional Command Center (`FACILITY_MANAGER`/`REGIONAL_APPROVER`/`AUDITOR`)**: Fixture A/B switcher, uncertainty KPI cards, virtualized/keyset-paginated risk queue, route/facility map with synchronized **"View as Data Table"** twin, actionable transfer cards + printable PDF download, procurement plan view, and Audit Chain verification trigger.
  3. **Approval, Break-Glass & What-If Workbench**: Review-before-approve modal with 30s undo window, WebAuthn / in-app single-use code (`autocomplete="one-time-code"`), Break-Glass dual-signature modal, delegation selector, and debounced What-If Simulator (sliders paired with numeric inputs & `-`/`+` buttons).
- Implement all 24 WCAG 2.2 AA controls (skip link, 3px focus ring, `scroll-padding-top`, `aria-live="polite"`, `320px` reflow, `24×24px+` targets).
- **Exit Gate:** `tsc --noEmit`, `eslint`, Vite production bundle budget check, and Playwright `@axe-core/playwright` + keyboard + 320px reflow + Light/Dark/Forced-Colors + `en`/`hi` E2E tests pass.

## Milestone 5: Simulation, Benchmarking, Docs, Vercel Config & Pre-Push Audit
- Implement `backend/scripts/bench.py` (50 facilities × 200 medicines latency/memory/bundle measurements) and `backend/scripts/simulate.py` (held-out Cox/Hawkes demand generator, 4 ablation arms, district-wide failure mode). Run both and record **real measured numbers** only.
- Configure Vercel deployment: root `vercel.json` (Vite frontend + FastAPI backend rewrites + nightly cron), `backend/main.py` ASGI entrypoint, seed script (`backend/scripts/seed.py` — never on request path), and verify fresh-clone install + build.
- Complete documentation: `README.md`, `docs/CRITERIA_EVIDENCE.md`, `docs/ACCESSIBILITY.md`, `docs/adr/ADR-001` through `ADR-009` (covering Vercel deployment + Errata), `CHANGELOG.md`.
- Run complete **Pre-Push Audit**: `git status`, `git ls-files`, secret scans (`gitleaks` / regex grep), `make lint arch-check typecheck sec-scan test a11y-ci bench`, `pip-audit`, `npm audit`, CycloneDX SBOM, fresh-clone verification, and produce the **PRE-PUSH AUDIT REPORT**.
