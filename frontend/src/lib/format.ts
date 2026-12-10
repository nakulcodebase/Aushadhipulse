import type { TransferItem } from "../api/client";

const inrFormatter = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0
});

const numberFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0
});

const decimalFormatter = new Intl.NumberFormat("en-IN", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1
});

export const formatInr = (value: number): string => inrFormatter.format(Math.round(value || 0));

export const formatNumber = (value: number): string => numberFormatter.format(value || 0);

export const formatDecimal = (value: number): string => decimalFormatter.format(value || 0);

export const formatDos = (value: number): string => `${decimalFormatter.format(value || 0)}d`;

export const formatPercent = (value: number): string => `${Math.round((value || 0) * 100)}%`;

export type Tone = "critical" | "warning" | "healthy" | "info" | "brand" | "neutral";

const STATUS_LABELS: Record<string, string> = {
  DRAFT: "Draft",
  PENDING_APPROVAL: "Pending approval",
  APPROVED: "Approved",
  DONOR_CONFIRMED: "Donor confirmed",
  DISPATCHED: "In transit",
  PARTIALLY_RECEIVED: "Partially received",
  RECEIVED: "Received",
  REJECTED: "Rejected",
  EXPIRED: "Expired",
  CANCELLED: "Cancelled"
};

const STATUS_TONES: Record<string, Tone> = {
  DRAFT: "neutral",
  PENDING_APPROVAL: "warning",
  APPROVED: "info",
  DONOR_CONFIRMED: "brand",
  DISPATCHED: "info",
  PARTIALLY_RECEIVED: "warning",
  RECEIVED: "healthy",
  REJECTED: "critical",
  EXPIRED: "critical",
  CANCELLED: "neutral"
};

export const statusLabel = (status: string): string =>
  STATUS_LABELS[status] ?? status.replaceAll("_", " ").toLowerCase();

export const statusTone = (status: string): Tone => STATUS_TONES[status] ?? "neutral";

const DRIVER_LABELS: Record<string, string> = {
  LEAD_TIME_STOCKOUT_MITIGATION: "Prevents a lead-time stockout",
  LEAD_TIME_BREACH_WITH_EXPIRY_RESCUE: "Prevents stockout and rescues expiring stock",
  FEFO_EXPIRY_RESCUE: "Rescues stock before expiry",
  COLD_CHAIN_RELAY: "Cold-chain relay corridor",
  PROCUREMENT_SHORTFALL: "Covers a procurement shortfall"
};

export const driverLabel = (code: string | null | undefined): string | null => {
  if (!code) return null;
  return DRIVER_LABELS[code] ?? code.replaceAll("_", " ").toLowerCase();
};

export const formatDate = (iso: string | null | undefined): string => {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
};

export const timeLeft = (iso: string | null | undefined): string => {
  if (!iso) return "—";
  const target = new Date(iso).getTime();
  if (Number.isNaN(target)) return "—";
  const diff = target - Date.now();
  if (diff <= 0) return "expired";
  const hours = Math.floor(diff / 3_600_000);
  if (hours >= 24) return `${Math.floor(hours / 24)}d ${hours % 24}h`;
  const mins = Math.floor((diff % 3_600_000) / 60_000);
  return `${hours}h ${mins}m`;
};

type JsonObject = Record<string, unknown>;

const asObject = (value: unknown): JsonObject =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? (value as JsonObject) : {};

const asString = (value: unknown): string | null =>
  typeof value === "string" && value.trim().length > 0 ? value : null;

const asNumber = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;

export interface TransferEvidence {
  quantityDisplay: string | null;
  corridor: string | null;
  batchNumber: string | null;
  expiryDate: string | null;
  stockoutBefore: number | null;
  stockoutAfter: number | null;
  wastageSaved: number | null;
  driver: string | null;
  relayCode: string | null;
}

export const readTransferEvidence = (evidence: Record<string, unknown>): TransferEvidence => {
  const why = asObject(evidence.why);
  const action = asObject(evidence.recommended_action);
  const entities = asObject(evidence.affected_entities);
  const batches = Array.isArray(entities.batches) ? entities.batches : [];
  const firstBatch = asObject(batches[0]);
  const impact = asObject(evidence.quantified_impact_range);
  const relay = asObject(entities.relay_facility);

  return {
    quantityDisplay: asString(action.quantity_display),
    corridor: asString(action.corridor),
    batchNumber: asString(firstBatch.batch_number),
    expiryDate: asString(firstBatch.expiry_date),
    stockoutBefore: asNumber(impact.stockout_probability_before),
    stockoutAfter: asNumber(impact.stockout_probability_after),
    wastageSaved: asNumber(impact.wastage_value_saved_inr),
    driver: asString(why.primary_driver),
    relayCode: asString(relay.id)
  };
};

export interface TransferFacts {
  quantity: string;
  batch: string;
  stockout: string;
  savings: string;
  route: string;
  batchExpiry: string | null;
}

export const transferFacts = (transfer: TransferItem): TransferFacts => {
  const ev = readTransferEvidence(transfer.evidence ?? {});
  const route = ev.corridor
    ? ev.corridor.split("(")[0]?.trim() ?? ev.corridor
    : `${transfer.from_facility_code} → ${transfer.to_facility_code}`;

  return {
    quantity: ev.quantityDisplay ?? `${formatNumber(transfer.quantity_base)} units`,
    batch: ev.batchNumber ?? "Auto-allocated",
    stockout:
      ev.stockoutBefore !== null && ev.stockoutAfter !== null
        ? `${formatPercent(ev.stockoutBefore)} → ${formatPercent(ev.stockoutAfter)}`
        : "—",
    savings: ev.wastageSaved ? formatInr(ev.wastageSaved) : "—",
    route,
    batchExpiry: ev.expiryDate ? formatDate(ev.expiryDate) : null
  };
};
