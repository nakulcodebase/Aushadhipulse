import React from "react";
import { Icon, type IconName } from "./Icon";

interface EmptyStateProps {
  icon?: IconName;
  title: string;
  text?: string;
}

export const EmptyState: React.FC<EmptyStateProps> = ({ icon = "info", title, text }) => (
  <div className="empty-state">
    <span className="empty-icon" aria-hidden="true">
      <Icon name={icon} size={21} />
    </span>
    <p className="empty-title">{title}</p>
    {text && <p className="empty-text">{text}</p>}
  </div>
);

export default EmptyState;
