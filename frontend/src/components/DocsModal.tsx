import React, { useEffect } from "react";
import { Icon } from "./Icon";

interface Props {
  open: boolean;
  onClose: () => void;
}

const REPO_URL = "https://github.com/nakulcodebase/AushadhiPulse";
const DOCS_URL = "https://github.com/nakulcodebase/AushadhiPulse/tree/main/docs";

/**
 * In-app Documentation & Architecture reference modal linked from landing page & footer.
 */
export const DocsModal: React.FC<Props> = ({ open, onClose }) => {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="docs-modal-title">
      <div className="modal-panel docs-modal-panel">
        <div className="modal-header">
          <div>
            <h2 id="docs-modal-title">AushadhiPulse Documentation</h2>
            <p className="card-sub">An Intelligent Supply System · Architecture, Fixtures &amp; API</p>
          </div>
          <button
            type="button"
            className="icon-btn ghost"
            aria-label="Close documentation"
            onClick={onClose}
          >
            <Icon name="close" size={18} />
          </button>
        </div>

        <div className="modal-body docs-sections">
          <section className="docs-block">
            <h3>1. Core Supply Intelligence Engine</h3>
            <ul className="sop-list">
              <li>
                <strong>Predictive Stockout Forecasting:</strong> Vectorized SBA/TSB intermittent
                demand + pre-trained LightGBM quantile inference with TreeSHAP feature contributions.
              </li>
              <li>
                <strong>FEFO Expiry Guard:</strong> Batch-level days-to-expiry simulation consuming
                recipient stock first under arc deadline <code>T_k = expiry_b - transit_a</code>.
              </li>
              <li>
                <strong>Two-Stage HiGHS MILP:</strong> Optimizes 1-hop and 2-hop cold-chain and
                vital relays while guaranteeing donor safety stock never drops below threshold.
              </li>
              <li>
                <strong>Transfer-Before-Buy Procurement:</strong> Offsets external orders by
                confirmed inbound transfers to eliminate redundant spend.
              </li>
            </ul>
          </section>

          <section className="docs-block">
            <h3>2. Hexagonal Architecture &amp; Security</h3>
            <ul className="sop-list">
              <li>
                <strong>Layering:</strong> Pure <code>domain</code> core (verified by{" "}
                <code>import-linter</code>) → <code>application</code> governance → FastAPI +
                PostgreSQL RLS <code>adapters</code>.
              </li>
              <li>
                <strong>Auth &amp; Audit:</strong> Argon2id passwords, 15-min memory JWT + rotating
                httpOnly refresh tokens, proposal-bound single-use step-up, and SHA-256 + Ed25519
                hash-chained audit logs.
              </li>
            </ul>
          </section>

          <section className="docs-block">
            <h3>3. Simulated Demo Fixtures</h3>
            <ul className="sop-list">
              <li>
                <strong>Fixture A (<code>problem_statement_xyz</code>):</strong> Literal{" "}
                <code>5/100/20 · 80/10/15 · 20/15/120</code> scenario (transfers <code>18</code>{" "}
                units B → A, raising DOS <code>4.0d → 18.4d</code>).
              </li>
              <li>
                <strong>Fixture B (<code>operational_multibatch</code>):</strong> 5 facilities,
                cold-chain blocks, cold-start clinic quarantine, 2-hop Oxytocin relay, and transfer
                savings.
              </li>
            </ul>
          </section>

          <div className="docs-ext-links">
            <a href={DOCS_URL} target="_blank" rel="noopener noreferrer" className="btn-link">
              <Icon name="book" size={16} />
              Browse /docs on GitHub
              <Icon name="external-link" size={14} />
            </a>
            <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className="btn-link">
              <Icon name="github" size={16} />
              Source Repository
              <Icon name="external-link" size={14} />
            </a>
            <a href="/api/health" target="_blank" rel="noopener noreferrer" className="btn-link">
              <Icon name="activity" size={16} />
              API Health JSON
              <Icon name="external-link" size={14} />
            </a>
          </div>
        </div>

        <div className="modal-footer">
          <button type="button" className="primary" onClick={onClose}>
            Close Docs
          </button>
        </div>
      </div>
    </div>
  );
};

export default DocsModal;
