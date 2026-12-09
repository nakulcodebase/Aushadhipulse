import React from "react";

interface RiskBadgeProps {
  level: "CRITICAL" | "WARNING" | "HEALTHY";
}

/**
 * Multi-channel risk indicator: distinct SVG icon + uppercase text + SVG pattern + W3C color (WCAG 1.4.1).
 */
export const RiskBadge: React.FC<RiskBadgeProps> = ({ level }) => {
  const cls = level.toLowerCase();
  return (
    <span className={`risk-badge ${cls}`}>
      {level === "CRITICAL" && (
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
          <defs>
            <pattern id="pat-crit" width="4" height="4" patternUnits="userSpaceOnUse">
              <path d="M-1,1 l2,-2 M0,4 l4,-4 M3,5 l2,-2" stroke="currentColor" strokeWidth="1" />
            </pattern>
          </defs>
          <polygon
            points="7,2 17,2 22,7 22,17 17,22 7,22 2,17 2,7"
            fill="url(#pat-crit)"
            stroke="currentColor"
            strokeWidth="2"
          />
        </svg>
      )}
      {level === "WARNING" && (
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
          <polygon
            points="12,3 22,20 2,20"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.2"
          />
          <circle cx="12" cy="15" r="1.5" fill="currentColor" />
        </svg>
      )}
      {level === "HEALTHY" && (
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2.2" />
          <path d="M8 12l3 3 5-5" fill="none" stroke="currentColor" strokeWidth="2.2" />
        </svg>
      )}
      <span>{level}</span>
    </span>
  );
};
