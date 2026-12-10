import React, { useEffect } from "react";

interface Props {
  open: boolean;
  onDone: () => void;
}

/**
 * Branded opening-capsule splash screen introducing AushadhiPulse.
 */
export const CapsuleSplash: React.FC<Props> = ({ open, onDone }) => {
  useEffect(() => {
    if (!open) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      onDone();
      return;
    }
    const doneTimer = window.setTimeout(onDone, 1450);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onDone();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(doneTimer);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, onDone]);

  if (!open) return null;

  return (
    <div
      className="capsule-splash"
      role="status"
      aria-live="polite"
      aria-label="Loading AushadhiPulse, an intelligent supply system"
    >
      <div className="capsule-stage">
        <div className="capsule-orbit" aria-hidden="true">
          <div className="capsule-glow" />
          <svg
            className="capsule-svg"
            viewBox="0 0 220 120"
            width="220"
            height="120"
            fill="none"
          >
            <defs>
              <linearGradient id="capLeftGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor="#3b82f6" />
                <stop offset="100%" stopColor="#1d4ed8" />
              </linearGradient>
              <linearGradient id="capRightGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor="#2dd4bf" />
                <stop offset="100%" stopColor="#0f766e" />
              </linearGradient>
            </defs>

            {/* Pulse wave revealed inside opening capsule */}
            <g className="capsule-core-pulse">
              <path
                className="capsule-pulse-line"
                d="M54 60 H84 L94 38 L108 82 L120 46 L129 60 H166"
                stroke="#5eead4"
                strokeWidth="3.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx="94" cy="38" r="3.2" fill="#93c5fd" />
              <circle cx="108" cy="82" r="3.2" fill="#5eead4" />
              <circle cx="120" cy="46" r="2.8" fill="#bfdbfe" />
            </g>

            {/* Left capsule shell */}
            <g className="capsule-half-left">
              <path
                d="M110 28 H64 C46.3 28 32 42.3 32 60 C32 77.7 46.3 92 64 92 H110 V28 Z"
                fill="url(#capLeftGrad)"
              />
              <path
                d="M64 36 H104"
                stroke="rgba(255,255,255,0.48)"
                strokeWidth="4"
                strokeLinecap="round"
              />
              <line x1="110" y1="28" x2="110" y2="92" stroke="rgba(255,255,255,0.3)" strokeWidth="2" />
            </g>

            {/* Right capsule shell */}
            <g className="capsule-half-right">
              <path
                d="M110 28 H156 C173.7 28 188 42.3 188 60 C188 77.7 173.7 92 156 92 H110 V28 Z"
                fill="url(#capRightGrad)"
              />
              <path
                d="M118 36 H154"
                stroke="rgba(255,255,255,0.38)"
                strokeWidth="3.5"
                strokeLinecap="round"
              />
              <line x1="110" y1="28" x2="110" y2="92" stroke="rgba(15,23,42,0.28)" strokeWidth="2" />
            </g>
          </svg>
        </div>

        <div className="capsule-copy">
          <div className="capsule-title">AushadhiPulse</div>
          <p className="capsule-subtitle">An Intelligent Supply System</p>
        </div>

        <div className="capsule-progress" aria-hidden="true">
          <span className="capsule-progress-bar" />
        </div>

        <button type="button" className="capsule-skip" onClick={onDone}>
          Skip intro
        </button>
      </div>
    </div>
  );
};

export default CapsuleSplash;
