# ADR-004: Worker Pool & Materialized Read-Model Decoupling

## Status
Accepted (Adapted for Vercel in ADR-009)

## Context
Interactive dashboard reads must stay fast (`< 200 ms` p95) without blocking on forecasting or MILP optimization.

## Decision
Persist precomputed `materialized_risk_summaries` read models in PostgreSQL with keyset pagination `(risk_score, facility_id, medicine_id)`. Incremental recompute runs on dirty positions or via scheduled nightly evaluation.

## Consequences
- Dashboard GET latency remains single-digit milliseconds under read load.
- Read models are eventually consistent between recompute triggers and display `computed_at`.
