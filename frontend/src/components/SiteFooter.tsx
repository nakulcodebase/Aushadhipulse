import React from "react";
import { Icon } from "./Icon";

interface Props {
  onOpenDocs: () => void;
  onOpenHelp: () => void;
  onReplayIntro?: () => void;
  compact?: boolean;
}

const REPO_URL = "https://github.com/nakulcodebase/AushadhiPulse";
const DOCS_URL = "https://github.com/nakulcodebase/AushadhiPulse/tree/main/docs";
const AUTHOR_URL = "https://github.com/nakulcodebase";

/**
 * Shared site footer rendered on the landing page and authenticated workspaces.
 */
export const SiteFooter: React.FC<Props> = ({
  onOpenDocs,
  onOpenHelp,
  onReplayIntro,
  compact = false
}) => (
  <footer className={compact ? "site-footer compact" : "site-footer"} aria-label="Site footer">
    <div className="site-footer-inner">
      <div className="footer-brand">
        <span className="footer-badge" aria-hidden="true">
          <Icon name="activity" size={15} strokeWidth={2.2} />
        </span>
        <div>
          <strong className="footer-title">AushadhiPulse — An Intelligent Supply System</strong>
          <p className="footer-meta">
            Made by{" "}
            <a href={AUTHOR_URL} target="_blank" rel="noopener noreferrer" className="footer-author">
              Nakul
            </a>{" "}
            · Simulated data only (Zero patient PHI/PII) · WCAG 2.2 AA · EN / HI
          </p>
        </div>
      </div>

      <nav className="footer-links" aria-label="Documentation and repository links">
        <button type="button" className="footer-link-btn" onClick={onOpenDocs}>
          <Icon name="book" size={15} />
          Docs
        </button>
        <a
          href={DOCS_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="footer-link"
        >
          <Icon name="file" size={15} />
          GitHub Docs
          <Icon name="external-link" size={13} />
        </a>
        <a
          href={REPO_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="footer-link"
        >
          <Icon name="github" size={15} />
          GitHub Repo
          <Icon name="external-link" size={13} />
        </a>
        <button type="button" className="footer-link-btn" onClick={onOpenHelp}>
          <Icon name="help" size={15} />
          SOP Guide
        </button>
        {onReplayIntro && (
          <button type="button" className="footer-link-btn" onClick={onReplayIntro}>
            <Icon name="sparkles" size={15} />
            Replay Intro
          </button>
        )}
      </nav>
    </div>
  </footer>
);

export default SiteFooter;
