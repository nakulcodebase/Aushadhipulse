# Changelog

All notable engineering corrections to the v4.2 blueprint are documented here and in `docs/adr/ADR-009-vercel-deployment.md`.

## [1.0.0] - 2026-12-09
### Blueprint Errata Applied
1. **Fixture A, Medicine X (`18` units `B -> A`, not `25`):** With $\pi_{\text{rec\_exp}} = 1.5 \cdot \pi_{\text{exp}}$, transferring `25` units yields weighted wastage `28.75` (`17.5 + 1.5 * 7.5`), whereas `18` units yields `25.25` (`24.5 + 1.5 * 0.5`). `FAC-A` DOS moves `4.0d -> 18.4d`; physical wastage floor (`25.0` units) still holds.
2. **Fixture B, Medicine X (`FAC-B -> FAC-C` 35 tabs):** `FAC-C` has a `35`-tab deficit (`320` on hand vs `355` needed). Optimizer now proposes both `FAC-B -> FAC-A (700)` and `FAC-B -> FAC-C (35)`; `FAC-B` retains `1,665 >= 989`.
3. **Fixture B, Medicine W (Oxytocin):** Removed erroneous claim of "rescuing near-expiry stock" (`FAC-B` consumes `160` in `20d` vs `60` expiring, so donor wastage risk is `0`).
4. **Single-Use Approval Code Delivery:** SMS/WhatsApp is Phase-2 only; single-use proposal-bound step-up codes are delivered in-app (`IN_APP`) or via registered WebAuthn authenticator, never SMS.
5. **Recipient-Expiry Guard (`T_k` + Recipient FEFO):** Defined arrival-adjusted bucket deadline $T_k = \text{expiry}_b - \text{transit}_a$ and enforced FEFO consumption of recipient's existing stock expiring $\le T_k$ prior to absorbing incoming transfers.
6. **Break-Glass Dual-Signature Co-Signers:** Restricted strictly to `FACILITY_MANAGER` + `REGIONAL_APPROVER` (explicitly excluding `ADMIN`), with state-machine edge, `CRITICAL` audit event, `24h` auditor escalation, and STRIDE/ADR coverage.
7. **Offline Queue Password Reset Protection:** Added dual-slot AES-256-GCM DEK wrapping (password KEK + 256-bit Recovery Key) and sync-before-reset guard so queued offline records are never orphaned.
8. **Causal Censoring Imputation:** Removed `[t+14]` post-origin look-ahead; imputation uses strictly causal past windows `[t-14, t-1]`.
9. **Honest Reporting:** Phase-2 channels exposed strictly as ports (`domain/ports/channels.py`); all reported metrics distinguish measured script outputs from design targets.
