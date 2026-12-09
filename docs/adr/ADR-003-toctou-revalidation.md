# ADR-003: Hard-Invariant TOCTOU Revalidation & Donor Physical Confirmation

## Status
Accepted

## Context
Expiring transfer proposals whenever routine daily dispensing increments `stock_version` causes excessive false cancellations during multi-hour regional approval workflows.

## Decision
`DRAFT` proposals remain advisory. Submitting to `PENDING_APPROVAL` acquires a batch `reserved_base` lock with severity-based TTL (`4h` Vital, `24h` Standard). Approval (`APPROVED`) and dispatch (`DISPATCHED`) revalidate hard domain invariants (`expires_at`, `not is_quarantined`, `data_confidence >= 0.60`, `donor_atp_after >= safety_reserve`, `on_hand >= qty`). If invariants fail, the proposal transitions to terminal `EXPIRED` and releases its batch lock. Mandatory `DONOR_CONFIRMED` requires the donor pharmacist to physically verify the shelf lot prior to dispatch.

## Consequences
- Eliminates phantom transfers and stale lock hoarding while permitting safe concurrent dispensing when donor ATP remains above reserve.
