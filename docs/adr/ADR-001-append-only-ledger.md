# ADR-001: Append-Only Inventory Ledger with Dual Timestamps

## Status
Accepted

## Context
Rural PHCs and SHCs sync stock movements intermittently across multiple devices. Mutable balance rows lose concurrent updates and obscure stockout intervals needed for censored demand correction.

## Decision
All stock events (`RECEIPT`, `DISPENSE`, `TRANSFER_OUT`, `TRANSFER_IN`, `IN_TRANSIT_WRITE_OFF`, `ADJUSTMENT`, `EXPIRY_WRITE_OFF`) are persisted in an append-only `inventory_ledger` table carrying both `client_occurred_at` and authoritative `server_recorded_at`, plus a unique `idempotency_key`. Derived balances (`on_hand_base`, `reserved_base`, `in_transit_base`, `quarantined_base`) and a monotonic integer `stock_version` are updated atomically. Negative offline collisions clamp `on_hand_base` at `0`, flag `is_negative_collision`, and freeze outbound transfers.

## Consequences
- Eliminates lost updates and enables idempotent offline replay.
- Preserves exact zero-stock intervals for causal censoring imputation.
- Requires database triggers / revoked `UPDATE`/`DELETE` privileges to protect ledger immutability.
