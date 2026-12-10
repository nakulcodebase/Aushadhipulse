import React, { useEffect } from "react";
import { Icon } from "./Icon";

interface Props {
  open: boolean;
  onClose: () => void;
}

/**
 * WCAG 3.2.6 Consistent Help SOP modal accessible from every view.
 */
export const HelpSopModal: React.FC<Props> = ({ open, onClose }) => {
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
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="sop-title">
      <div className="modal-panel">
        <div className="modal-header">
          <div>
            <h2 id="sop-title">AushadhiPulse Standard Operating Guide</h2>
            <p className="card-sub">Governance rules that apply to every workspace.</p>
          </div>
          <button
            type="button"
            className="icon-btn ghost"
            aria-label="Close guide"
            onClick={onClose}
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <div className="modal-body">
          <ul className="sop-list">
            <li>
              <strong>Segregation of Duties (SoD):</strong> The proposer of a transfer or purchase
              order cannot approve it, even via out-of-office delegation.
            </li>
            <li>
              <strong>Step-Up &amp; Break-Glass:</strong> Standard approvals require a
              proposal-bound single-use in-app code (or WebAuthn). Vital emergencies (&lt; 24h DOS)
              during outages require dual signatures from <code>FACILITY_MANAGER</code> +{" "}
              <code>REGIONAL_APPROVER</code> (ADMIN excluded).
            </li>
            <li>
              <strong>Offline Encryption:</strong> Queued counts are encrypted at rest in IndexedDB
              with AES-256-GCM. Save your Recovery Key before resetting your password.
            </li>
            <li>
              <strong>Simulated Data Notice:</strong> All inventory counts, clinic names, and
              forecasts shown in this demo are simulated; zero patient PHI/PII is collected.
            </li>
          </ul>
        </div>
        <div className="modal-footer">
          <button type="button" className="primary" onClick={onClose}>
            Close Guide
          </button>
        </div>
      </div>
    </div>
  );
};
