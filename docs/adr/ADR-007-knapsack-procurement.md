# ADR-007: Transfer-Before-Buy Bounded Knapsack Procurement

## Status
Accepted

## Context
Ad-hoc procurement ordering ignores pending/approved inbound inter-facility transfers and violates MOQ or ring-fenced budget boundaries.

## Decision
Net gross horizon replenishment deficits against approved/planned inbound transfers and in-transit orders, round to vendor MOQ, cap by shelf-life absorption, and optimize via bounded knapsack maximizing VEN-weighted stockout risk reduction within ring-fenced `procurement_budget_remaining`.

## Consequences
- Prevents duplicate purchasing (e.g., Fixture B `FAC-A` Amoxicillin drops `2,000 -> 1,000` tabs, saving `₹2,500`).
