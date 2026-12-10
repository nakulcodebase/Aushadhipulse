import React from "react";
import { Icon, type IconName } from "./Icon";

interface StatCardProps {
  label: string;
  value: string;
  hint: string;
  icon: IconName;
  tone?: "danger" | "warning" | "success" | "brand";
}

export const StatCard: React.FC<StatCardProps> = ({ label, value, hint, icon, tone }) => (
  <article className={`stat-card${tone ? ` tone-${tone}` : ""}`}>
    <div className="stat-top">
      <span className="stat-label">{label}</span>
      <span className="stat-icon" aria-hidden="true">
        <Icon name={icon} size={19} />
      </span>
    </div>
    <strong className="stat-value">{value}</strong>
    <span className="stat-hint">{hint}</span>
  </article>
);

export default StatCard;
