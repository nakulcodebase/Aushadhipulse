import React, { useEffect } from "react";
import type { Translations } from "../i18n/translations";
import { Icon } from "./Icon";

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
        <div className="modal-header">
          <div>
            <h2 id="sess-title">{t.sessionWarningTitle}</h2>
            <p className="card-sub">Timing is adjustable — extend without losing work.</p>
          </div>
          <button
            type="button"
            className="icon-btn ghost"
            aria-label="Dismiss session warning"
            onClick={onDismiss}
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <div className="modal-body">
          <p className="alert-inline info" style={{ margin: 0 }}>
            <Icon name="clock" size={16} />
            Your 15-minute access session expires in <strong>{secondsLeft}s</strong>.
          </p>
          <p className="card-sub" style={{ margin: 0 }}>
            Your encrypted offline queue stays intact — extend now to avoid interrupting unsaved
            work.
          </p>
        </div>
        <div className="modal-footer">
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
