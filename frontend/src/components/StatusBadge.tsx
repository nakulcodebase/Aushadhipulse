import React from "react";
import { statusLabel, statusTone, type Tone } from "../lib/format";

interface StatusBadgeProps {
  status: string;
  label?: string;
  tone?: Tone;
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({ status, label, tone }) => (
  <span className={`badge ${tone ?? statusTone(status)}`}>
    <span className="badge-dot" aria-hidden="true" />
    {label ?? statusLabel(status)}
  </span>
);

export default StatusBadge;
