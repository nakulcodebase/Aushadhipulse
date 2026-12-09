# AushadhiPulse — Engineering Analysis & Architectural Decisions

**Baseline Source of Truth:** `aushadhipulse_project_blueprint_architecture (6).md` (v4.2)  
**Target Deployment Runtime:** Vercel (Static Vite SPA + FastAPI Python Serverless Function + Managed Serverless PostgreSQL + Vercel Cron)  
**Status:** Step 1 Analysis (Pre-Implementation)

---

## 1. Executive Analysis & System Boundaries

AushadhiPulse is a human-in-the-loop last-mile essential medicine supply intelligence platform built on simulated data only (zero PHI/PII). Its core value hinges on five tightly coupled capabilities:
1. **Predictive Stockout Intelligence** (censored demand correction, Syntetos-Boylan demand classification, SBA/TSB + LightGBM quantile forecasting, cold-start tier priors, and empirical lead-time safety stock).
2. **Batch-Level FEFO Expiry Intelligence** (lot-by-lot depletion over 7d/14d/60d horizons, wastage valuation, rescue/dispense/return directives).
3. **Two-Stage Redistribution Optimization** (donor safety-stock preservation, asymmetric recipient expiry penalty, cumulative arrival-adjusted recipient expiry guard, 2-hop Vital relays, vehicle/budget consolidation with dual-penalty re-solve, and greedy ATP fallback).
4. **Transfer-Before-Buy Procurement Planning** (netting approved/pending inbound transfers, MOQ/shelf-life constraints, bounded knapsack within ring-fenced procurement vs. transport budgets).
5. **Grounded AI Explanations & Human-in-the-Loop Governance** (`ExplanationEvidence` JSON with TreeSHAP/SBA attributions, deterministic `en`/`hi` templates + optional regex-verified LLM narrator, 10-state TOCTOU-hardened approval lifecycle, SoD, step-up auth, break-glass dual signature, and hash-chained Ed25519-checkpointed audit logs).

---

## 2. Requirement-to-Module Map (`R1`–`R12`)

| Req ID | Requirement | Scope | Hexagonal Layer & Target Modules | Key Invariants / Contracts |
| :--- | :--- | :--- | :--- | :--- |
| **R1** | Append-only inventory ledger & monotonic `stock_version` | `DEMO-CRITICAL` | `domain/ledger.py`, `application/inventory_service.py`, `adapters/postgres/ledger_repo.py` | Immutable rows; dual timestamps (`client_occurred_at`, `server_recorded_at`); `on_hand`, `reserved`, `in_transit`, `quarantined`, `ATP`; `stock_version` monotonic. |
| **R2** | Adaptive probabilistic forecasting (Censored + SBA/TSB/LGBM + Cold-Start) | `DEMO-CRITICAL` | `domain/forecasting.py`, `domain/imputation.py`, `adapters/ml/lgbm_forecaster.py` | Causal censoring imputation (no post-origin look-ahead); ADI=1.32 / CV²=0.49 cutoffs; $P_{10}$–$P_{90}$ + $P(\text{stockout within } H)$. |
| **R3** | Stale-data & offline collision quarantine | `DEMO-CRITICAL` | `domain/staleness.py`, `application/sync_service.py` | Confidence `< 0.60` or negative collision clamps `on_hand` at `0`, sets `NEGATIVE_STOCK_ANOMALY`, freezes outbound transfers, emits `VERIFY_STOCK_FIRST`. |
| **R4** | Batch-level FEFO expiry intelligence & rescue directives | `DEMO-CRITICAL` | `domain/expiry.py` | Lot depletion sorted by `expiry_date` ASC; 7d/14d/60d projections; wastage in units & INR; rescue/dispense/return actions. |
| **R5** | Two-stage MILP redistribution + 2-hop Vital relays + corridor feedback | `DEMO-CRITICAL` | `domain/optimizer.py`, `domain/ports/solver.py`, `adapters/solvers/milp_solver.py` | Donor never below `SS + D_H`; $\pi_{\text{rec\_exp}} = 1.5\pi_{\text{exp}}$; $T_k = \text{expiry}_b - \text{transit}_a$ with recipient FEFO; 300 ms/med cap + greedy ATP fallback. |
| **R6** | Invariant TOCTOU state machine & printable Transfer PDF | `DEMO-CRITICAL` | `domain/governance.py`, `application/transfer_service.py`, `adapters/pdf/transfer_pdf.py` | 10-state machine (`DRAFT`→`PENDING_APPROVAL`→`APPROVED`→`DONOR_CONFIRMED`→`DISPATCHED`→`RECEIVED`/`PARTIALLY_RECEIVED` + `REJECTED`/`CANCELLED`/`EXPIRED`); 4h/24h TTLs; pure-Python PDF. |
| **R7** | Transfer-before-buy bounded knapsack procurement | `BUILT` | `domain/procurement.py`, `application/procurement_service.py` | Gross deficit minus inbound transfers/in-transit; MOQ rounding; shelf-life guard; ring-fenced procurement vs. transport budgets; SoD approval. |
| **R8** | `ExplanationEvidence` + verified narrator + What-If simulator | `DEMO-CRITICAL` | `domain/explanations.py`, `domain/what_if.py`, `application/narrator.py` | Deterministic `en`/`hi` templates from `ExplanationEvidence`; strict numeric/entity regex gate on optional LLM; stateless counterfactual What-If. |
| **R9** | Master data & empirical supplier lead-time estimation | `BUILT` | `domain/lead_time.py`, `domain/master_data.py` | Canonical codes, INN synonyms, UoM/pack conversions, VEN/AWaRe, Gamma fallback when $\sigma_L/\bar{L} > 0.5$. |
| **R10** | Held-out evaluation simulation & benchmark harness | `BUILT` | `backend/scripts/simulate.py`, `backend/scripts/bench.py` | Independent Cox/Hawkes demand generator; 4 ablation arms + district-wide failure mode; real measured p50/p95 latencies. |
| **R11** | Defense-in-depth security, RLS, audit chain, drift monitoring | `BUILT` | `application/authz.py`, `application/auth_service.py`, `application/audit_service.py`, `adapters/postgres/rls.py` | Deny-by-default `authorize()`, PG RLS (`SET LOCAL`), Argon2id + lockout, 15m JWT + rotating refresh family, WebAuthn/in-app OTP, break-glass, Ed25519 audit chain, WAPE/bias drift check. |
| **R12** | WCAG 2.2 AA bilingual (`en`/`hi`) React SPA + encrypted offline PWA | `BUILT` | `frontend/src/` (`features/`, `a11y/`, `crypto/`, `i18n/`) | 24 WCAG criteria, W3C contrast (`scripts/contrast.py`), chart↔table parity, `320px` reflow, forced-colors, DEK/KEK IndexedDB + recovery key. |
| **P2** | SMS/WhatsApp intake, Voice/OCR capture, IoT cold-chain telemetry | `PHASE-2` | `domain/ports/channels.py` | **Ports/Protocols only** (no mock-up masquerading as built; carrier-verified signature contract documented). |

---

## 3. Vercel Serverless Constraints & Runtime Adaptation Analysis

Per official Vercel documentation verified before design:

| Platform Dimension | Verified Vercel Limit / Behavior | Design Impact & Adaptation |
| :--- | :--- | :--- |
| **Python Runtime & Framework** | Python 3.12 (default), 3.13, 3.14 natively supported. FastAPI deployed as a single ASGI serverless function (`backend/main.py` or `api/index.py`) or via `vercel.json` `services` (monorepo `frontend/` Vite + `backend/` FastAPI with `/api/:path*` rewrite). | Use standard FastAPI ASGI entrypoint + Vite static build in `frontend/dist`. Prefer explicit `vercel.json` routing (`/api/:path*` → backend, `/(.*)` → frontend SPA) with `frontend/` built as static assets on Vercel CDN. |
| **Python Bundle Size** | Standard uncompressed limit: **500 MB** for Python functions (Large Functions Beta up to 5 GB on Fluid Compute). | Keep backend bundle well under **500 MB** (target `< 180 MB`) without relying on beta flags: **no `statsforecast`** (pulls numba/llvmlite), **no `shap`** (use LightGBM `pred_contrib=True`), **no WeasyPrint/Chromium** (use pure-Python `fpdf2` + print CSS HTML). Compare `scipy` (HiGHS) vs `ortools` (CBC) wheel sizes & solve times empirically. |
| **Execution Duration (`maxDuration`)** | **Hobby:** max **300s** (5 min), **2 GB** memory (1 vCPU). **Pro:** up to **800s** (1800s Beta), **4 GB** memory. | Design every HTTP request to complete in `< 2s` (reads `< 200 ms`, MILP capped at `300 ms/medicine`, pruned to active imbalanced SKUs). Nightly batch recompute & drift check run via Vercel Cron chunked per medicine well within `300s`. |
| **Cron Jobs** | Configured in `vercel.json` (`crons`, UTC). **Hobby:** 15-minute jitter window (max frequency every 15 min). **Pro:** 1-minute resolution. Production deployments only. | Schedule nightly drift/WAPE evaluation + full recompute once daily (`"0 2 * * *"` UTC), authenticated via `Authorization: Bearer <CRON_SECRET>` header verification. |
| **Statelessness & Concurrency** | No shared in-memory state across function instances; no persistent `docker-compose` worker pool in production. | Replace Redis/worker pool in production with: (1) PostgreSQL materialized/summary read-model tables refreshed incrementally on dirty flags, (2) DB-backed token-bucket rate-limit table, (3) `pg_advisory_xact_lock` for audit chain serialization. Keep `docker-compose.yml` strictly for local development. |
| **Database & Pooling** | Managed serverless PostgreSQL (Neon/Supabase) uses transaction-mode connection pooling (`PgBouncer`). | Set RLS session variables using `SET LOCAL` inside each transaction (`BEGIN ... SET LOCAL app.current_facility_id = ...`), never session-level `SET`. Use `pg_advisory_xact_lock` (transaction-scoped). Run Alembic migrations & seeding from CI/CLI only — **never on request path**. |
| **Secrets & KMS** | Environment variables in Vercel dashboard. | All secrets (`DATABASE_URL`, `JWT_SECRET_KEY`, `AUDIT_ED25519_PRIVATE_KEY`, `CRON_SECRET`, optional `LLM_API_KEY`) read exclusively from env vars. Document KMS upgrade path for Ed25519 in `ADR-009`. |

---

## 4. Known Blueprint Errata & Resolutions

All 9 known blueprint flaws are corrected from day one and will be recorded in ADRs / `CHANGELOG.md`:

1. **Erratum 1 — Fixture A, Medicine X (`18` units `B → A`, not `25`):**
   - Blueprint §5.1 & §11 claimed `25` units `B → A`.
   - Exact math with $\pi_{\text{rec\_exp}} = 1.5 \cdot \pi_{\text{exp}}$ ($\pi_{\text{exp}} = 1.0$) and 14-day demand $14 \times 1.25 = 17.5$ at both `A` and `B`:
     - At `x = 25`: `B` retains $60 - 25 = 35$ expiring units $\rightarrow$ donor wastage $e_B = 35 - 17.5 = 17.5$; `A` receives $25$ expiring units $\rightarrow$ recipient overstock wastage $w_A = 25 - 17.5 = 7.5$. Weighted wastage = $17.5 + 1.5(7.5) = \mathbf{28.75}$.
     - At `x = 18` (minimum integer transfer clearing `A`'s deficit $G_A = \lceil 22.5 - 5 \rceil = 18$): `B` retains $60 - 18 = 42$ expiring units $\rightarrow e_B = 42 - 17.5 = 24.5$; `A` receives $18 \rightarrow w_A = 18 - 17.5 = 0.5$. Weighted wastage = $24.5 + 1.5(0.5) = \mathbf{25.25}$ ($< 28.75$).
     - Physical total wastage at `x = 18` is $24.5 + 0.5 = \mathbf{25.0}$ units (preserving the 25-unit physical absorption floor), and `A`'s DOS moves $5/1.25 = \mathbf{4.0\text{d}} \rightarrow (5+18)/1.25 = \mathbf{18.4\text{d}}$. Golden test & UI assertions must verify **18 units**, **18.4d**, and **25.25 vs 28.75**.
2. **Erratum 2 — Fixture B, Medicine X (`B → C` 35 tabs):**
   - `FAC-C` has `320` on hand vs $14 \times 20 + 75 = 355$ needed $\rightarrow$ **35-tab deficit**.
   - Optimizer must propose both `B → A` (`700` tabs, bounded by lane/dispatch cap of `700` tabs on `FAC-B → FAC-A`) and `B → C` (`35` tabs). Total sent = `735`; `FAC-B` retains $2400 - 735 = 1665 \ge 989$ (`14*60 + 149`).
3. **Erratum 3 — Fixture B, Medicine W (Oxytocin):**
   - `FAC-B` has `180` ampoules (`8/day`, `60` expiring in `20d`). Over `20d`, `B` consumes $20 \times 8 = 160 > 60$, so `B` has **zero wastage risk**. Remove all claims of "rescuing near-expiry stock" for Medicine W; the 2-hop relay `B → A → E` (`30` ampoules) addresses `FAC-E`'s critical `1.5d → 9.0d` stockout risk.
4. **Erratum 4 — Single-Use Approval Code Delivery:**
   - SMS/WhatsApp is `PHASE-2`. Deliver single-use proposal-bound step-up codes **in-app** (displayed in a dedicated step-up challenge drawer / registered authenticator or dev email adapter), never SMS.
5. **Erratum 5 — Recipient-Expiry Guard (`T_k` and Recipient FEFO):**
   - Define the arrival-adjusted bucket deadline per arc $a$ and batch $b$ as $T_k = \text{expiry}_b - \text{transit}_a$.
   - Recipient's existing batches expiring on or before $T_k$ are consumed **first** under FEFO before incoming batch $b$ can absorb remaining recipient demand up to $T_k$:
     $$\text{absorbable}_{j,k} = \max\left(0,\; \hat{d}_j \cdot \max(0, T_k - \text{today}) - \sum_{b' \in \text{existing}(j),\, \text{exp}_{b'} \le T_k} q_{j,b'}\right)$$
   - In Fixture A (`FAC-A`'s `5` units are standard long-dated stock with expiry $> 14\text{d}$), existing stock expiring $\le 14\text{d}$ is `0`, yielding $\text{absorbable} = 17.5$ and exact agreement with Erratum 1.
6. **Erratum 6 — Break-Glass Dual-Signature Co-Signers:**
   - Co-signers must be `FACILITY_MANAGER` + `REGIONAL_APPROVER` **only** — `ADMIN` is explicitly excluded (replaces blueprint §8.1 mention of `or ADMIN`).
   - Add dedicated state-machine transition `PENDING_APPROVAL → APPROVED (break_glass=True)` with `break_glass_reason`, `break_glass_cosigner_id`, mandatory `CRITICAL` audit event, `24h` post-incident auditor flag, STRIDE row, and ADR documentation.
7. **Erratum 7 — Offline Queue Password Reset Safety:**
   - Because IndexedDB records are encrypted with a DEK wrapped by a KEK derived from the user's password or WebAuthn PRF, an out-of-band password reset would orphan the wrapped DEK unless handled.
   - Implement **dual-slot DEK wrapping**: Slot 1 = current password/WebAuthn-PRF KEK; Slot 2 = user-generated **Recovery Key** (256-bit high-entropy key displayed once on device enrollment / printable backup) + **sync-before-reset** check in the UI so unsynced records are flushed online before credential reset or unwrapped via the Recovery Key after reset.
8. **Erratum 8 — Causal Censoring Imputation (No Look-Ahead):**
   - Blueprint §3.1 wrote `[t-14, t+14]`. During backtesting (and live forecasting at origin $t_0$), imputation MUST strictly use observations **prior to the forecast origin** ($[t-14, t-1]$ or available uncensored days $\le t_0$ with tier-peer fallback), guaranteeing zero future data leakage.
9. **Erratum 9 — Honest Feature Labeling & Measured Benchmarks:**
   - Label `PHASE-2` ports explicitly as ports/unimplemented adapters; distinguish **Target** budgets from **Measured** numbers produced by actual `scripts/bench.py`, `scripts/simulate.py`, and `scripts/contrast.py` runs.

---

## 5. Technical Decisions, Ambiguities & Mitigations

| Topic | Ambiguity / Risk | Engineering Decision |
| :--- | :--- | :--- |
| **MILP Solver Choice (`ortools` vs `scipy.optimize.milp`)** | Blueprint specifies OR-Tools `CBC`, while Vercel Python has a 500 MB bundle limit. `ortools` wheels are ~80–120 MB; `scipy` (HiGHS) is ~90 MB and also powers statistical Gamma/NegBin quantiles. | Keep MILP solver behind `domain/ports/solver.py`. Measure exact wheel sizes and 300 ms solve latency for both (`scipy` HiGHS vs `ortools` CBC) during Milestone 3; choose the one that fits cleanly under 500 MB total bundle and beats the 300 ms/med cap (likely `scipy` HiGHS since `scipy` already covers Gamma/NegBin, avoiding duplicate ~100 MB solver binaries, unless `ortools` is measurably faster and fits). Document the measured comparison in `ADR-009`. |
| **LightGBM Model Artifact** | Pre-trained LightGBM model must be committed without bloated training dependencies (`shap`, `statsforecast`). | Train a compact, reproducible LightGBM quantile booster (`P10`, `P50`, `P90`) offline via a script on synthetic multi-clinic panel data and commit the lightweight `.txt`/`.json` booster files (`< 200 KB`). Compute TreeSHAP at inference via `booster.predict(X, pred_contrib=True)` (built into `lightgbm`). |
| **Pure-Python PDF** | Blueprint §11 opens `/transfers/{id}/document.pdf`, while Vercel lacks headless Chromium. | Use pure-Python `fpdf2` (~300 KB, MIT/LGPL, zero native C/system deps) to generate valid, crisp PDF gate passes with Unicode/Devanagari or ASCII/Latin fallback + formal sign-off block, plus a print-styled HTML endpoint/view. |
| **PostgreSQL Availability in Local CI/Test Env** | Local environment lacks `docker` and `psql` binaries (verified during environment check: `which docker psql` empty). | Write full PostgreSQL 16 Alembic migrations (RLS policies, `REVOKE UPDATE, DELETE`, `pg_advisory_xact_lock`, partial/keyset indexes), test SQLite-isolated domain & SQLAlchemy unit/API suites locally, and verify PG-specific SQL/RLS logic via static migration checks + conditional PG integration tests (`TEST_DATABASE_URL`) so it runs seamlessly against Neon/Supabase or GitHub Actions PostgreSQL service. State honestly in test reports what ran on SQLite vs PostgreSQL. |
| **Auth Tokens & Refresh Cookies in Browser + API** | Access JWT (`15m`) in memory + refresh token in `httpOnly; Secure; SameSite=Strict` cookie; CSRF protection on `/auth/refresh`. | On `http://localhost` (dev), set `Secure` conditionally based on request scheme (`https` or `ENVIRONMENT=production`) so local HTTP tests work while production enforces `Secure`. Include double-submit CSRF header (`X-CSRF-Token`) on `/auth/refresh`. |
| **Fixture B `FAC-B -> FAC-A` `700`-tab Cap** | Blueprint §5.2 has `FAC-B` `ATP=1,411` and `FAC-A` gross deficit `1,634`, yet optimal `B → A` is `700` tabs (leaving `FAC-A` to procure `1,000` tabs). | Model `FACILITY_LANES` (`FAC-B -> FAC-A`) with a realistic daily dispatch/lane cap of `700` base units (70 strips, e.g., courier/cold-box weight & parcel allocation cap), so Stage 1 MILP naturally selects `700` for `B -> A` and `35` for `B -> C` (`total = 735 <= 1411`). |
| **Fixture B `MED-W` `30`-ampoule Cap** | `FAC-E` deficit is `34` (`4*7 + 12 - 6 = 34`), yet relay transfers `30` ampoules (`1.5d -> 9.0d`). | Model `MED-W` pack/relay cold-box lot step (`units_per_pack = 10` or relay cold-box max `30` ampoules / `3` packs), so `B -> A -> E` sends `30` ampoules cleanly (`(6+30)/4 = 9.0d`). |

---

## 6. Risk Register

| Risk | Likelihood | Impact | Mitigation |
| :--- | :--- | :--- | :--- |
| Vercel Python bundle exceeds 500 MB uncompressed limit | Medium | High | Avoid `statsforecast`, `shap`, `weasyprint`, `pandas` (use `numpy` + `lightgbm` + `scipy` or `ortools` — measure exact site-packages size in `scripts/bench.py` / CI). |
| MILP solver exceeds 300 ms/medicine on 50×200 scale | Low | Medium | Prune to active imbalanced SKUs (`~35/200`), hard `300 ms` time limit, warm-start, deterministic ATP-bounded greedy fallback. |
| Look-ahead leakage or SoD bypass via delegation | Medium | High | Causal censoring window `[t-14, t-1]`; SoD invariant `actor.id != proposal.proposed_by` evaluated *after* delegation resolution; Hypothesis property tests. |
| Offline IndexedDB records lost on password reset | Medium | High | Dual-slot DEK wrapping (KEK + Recovery Key) + mandatory sync-before-reset prompt. |
| Hand-crafted or stale contrast ratios in docs | Low | Medium | Generate §9.2 contrast table directly from `backend/scripts/contrast.py` W3C luminance calculation and assert in `make a11y-ci`. |
