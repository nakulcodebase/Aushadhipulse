# ADR-002: Two-Stage MILP Decomposition with Corridor Fixed Charges & 2-Hop Vital Relays

## Status
Accepted

## Context
Simultaneously packing multi-medicine batch allocations, 2-hop relay routes, and shared vehicle weight/volume/budget limits in a single monolithic MILP exceeds serverless latency budgets.

## Decision
Decompose optimization into Stage 1 (per-medicine MILP with donor `ATP` safety-stock preservation, asymmetric recipient-expiry penalty $\pi_{\text{rec\_exp}} = 1.5\pi_{\text{exp}}$, arrival-adjusted recipient FEFO guard $T_k = \text{expiry}_b - \text{transit}_a$, corridor fixed charges, and precomputed 2-hop `Donor -> Hub -> Dest` relays for `Vital` medicines without feasible direct lanes) and Stage 2 (cross-medicine physical leg consolidation feeding dual penalties $\lambda_a$ back to Stage 1 for up to 2 re-solve iterations). Each Stage-1 solve is capped at `300 ms` with deterministic ATP-bounded greedy fallback.

## Consequences
- Keeps single-medicine MILP mean solve time well under `30 ms` on 50×200 networks.
- Prevents expiry dumping onto recipients (Errata #1 & #5) and prevents donor cascades.
