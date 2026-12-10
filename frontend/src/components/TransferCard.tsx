import React from "react";
import type { TransferItem } from "../api/client";
import {
  driverLabel,
  formatDate,
  readTransferEvidence,
  timeLeft,
  transferFacts
} from "../lib/format";
import { Icon } from "./Icon";
import { StatusBadge } from "./StatusBadge";

interface TransferCardProps {
  transfer: TransferItem;
  actions?: React.ReactNode;
  showPdf?: boolean;
}

export const TransferCard: React.FC<TransferCardProps> = ({ transfer, actions }) => {
  const facts = transferFacts(transfer);
  const evidence = readTransferEvidence(transfer.evidence ?? {});
  const driver = driverLabel(evidence.driver);
  const relay = evidence.relayCode;
  const ttl = timeLeft(transfer.expires_at);

  return (
    <article className="transfer-card">
      <div className="transfer-head">
        <div className="transfer-title">
          <span className="transfer-sku">{transfer.medicine_sku}</span>
          <span className="transfer-med">{transfer.medicine_name}</span>
        </div>
        <div className="transfer-badges">
          {transfer.is_break_glass && <span className="badge breakglass">Break-glass</span>}
          <StatusBadge status={transfer.status} />
        </div>
      </div>

      <div className="route" aria-label={`Transfer route ${transfer.from_facility_code} to ${transfer.to_facility_code}`}>
        <span className="route-node donor">
          <Icon name="building" size={13} />
          <span className="node-code">{transfer.from_facility_code}</span>
          <span className="muted">Donor</span>
        </span>
        <span className="route-arrow" aria-hidden="true">
          <Icon name="arrow-right" size={14} />
        </span>
        {relay && (
          <>
            <span className="route-node relay">
              <Icon name="truck" size={13} />
              <span className="node-code">{relay}</span>
              <span className="muted">Relay</span>
            </span>
            <span className="route-arrow" aria-hidden="true">
              <Icon name="arrow-right" size={14} />
            </span>
          </>
        )}
        <span className="route-node recipient">
          <Icon name="building" size={13} />
          <span className="node-code">{transfer.to_facility_code}</span>
          <span>Recipient</span>
        </span>
      </div>

      <div className="transfer-facts">
        <div className="fact">
          <span className="fact-label">Quantity</span>
          <span className="fact-value">{facts.quantity}</span>
        </div>
        <div className="fact">
          <span className="fact-label">Batch</span>
          <span className="fact-value">{facts.batch}</span>
        </div>
        <div className="fact">
          <span className="fact-label">Stockout risk</span>
          <span className="fact-value">{facts.stockout}</span>
        </div>
        <div className="fact">
          <span className="fact-label">Wastage saved</span>
          <span className={`fact-value${facts.savings !== "—" ? " positive" : ""}`}>
            {facts.savings}
          </span>
        </div>
      </div>

      <div className="meta-row">
        <span>
          TTL: <strong>{ttl}</strong>
        </span>
        {facts.batchExpiry && (
          <span>
            Batch expiry: <strong>{formatDate(facts.batchExpiry)}</strong>
          </span>
        )}
        <span>
          Lane: <strong>{facts.route}</strong>
        </span>
      </div>

      <details className="disclosure">
        <summary>Why this recommendation?</summary>
        <div className="disclosure-body">
          {driver && (
            <p>
              <strong>Primary driver:</strong> {driver}
            </p>
          )}
          <p>{transfer.narrative}</p>
          {transfer.break_glass_reason && (
            <p>
              <strong>Break-glass reason:</strong> {transfer.break_glass_reason}
            </p>
          )}
        </div>
      </details>

      {actions && <div className="transfer-actions">{actions}</div>}
    </article>
  );
};

export default TransferCard;
