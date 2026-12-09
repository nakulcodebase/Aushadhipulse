# ADR-006: Serialized Hash-Chained Audit Log with Ed25519 Checkpoints & Break-Glass Governance

## Status
Accepted (Includes Erratum #6)

## Context
Regulated drug-supply approvals—including offline Break-Glass overrides—require non-repudiation and tamper evidence even against privileged DB mutation attempts.

## Decision
Audit records canonicalize JSON payloads, compute SHA-256 `payload_hash` and chained `entry_hash` under PostgreSQL `pg_advisory_xact_lock`, revoke `UPDATE`/`DELETE` privileges, attach `BEFORE UPDATE OR DELETE` abort triggers, and emit Ed25519-signed checkpoints (`audit_checkpoints`). Break-glass dual-signature overrides require `FACILITY_MANAGER` + `REGIONAL_APPROVER` **only** (`ADMIN` excluded), log at `CRITICAL` severity, and schedule `24h` auditor review.

## Consequences
- Any modification to historical audit rows or checkpoints is immediately flagged by `GET /api/v1/audit-logs/verify`.
