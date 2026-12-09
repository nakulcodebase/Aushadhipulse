import React, { useEffect } from "react";
import type { Translations } from "../i18n/translations";

interface Props {
  open: boolean;
  secondsLeft: number;
  onExtend: () => void;
  onDismiss: () => void;
  t: Translations;
}

/**
 * WCAG 2.2.1 Timing Adjustable session expiry warning modal.
 */
export const SessionTimeoutModal: React.FC<Props> = ({
  open,
  secondsLeft,
  onExtend,
  onDismiss,
  t
}) => {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onDismiss]);

  if (!open) return null;
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="sess-title">
      <div className="modal-panel">
        <h2 id="sess-title">{t.sessionWarningTitle}</h2>
        <p>
          Your 15-minute access session expires in <strong>{secondsLeft}s</strong>. Extend now to
          avoid interrupting unsaved work.
        </p>
        <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
          <button type="button" className="primary" onClick={onExtend}>
            {t.extendSession}
          </button>
          <button type="button" onClick={onDismiss}>
            Dismiss
          </button>
        </div>
      </div>
    </div>
  );
};
