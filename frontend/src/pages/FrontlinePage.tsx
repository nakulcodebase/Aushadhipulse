import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  type AuthUser,
  type FacilityItem,
  type MedicineItem,
  type RiskSummaryItem,
  type TransferItem
} from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { FacilityInventoryManager } from "../components/FacilityInventoryManager";
import { Icon } from "../components/Icon";
import { RiskBadge } from "../components/RiskBadge";
import { StatusBadge } from "../components/StatusBadge";
import { offlineQueue, type OfflineLedgerPayload } from "../crypto/offlineQueue";
import { formatDecimal, formatDos, formatNumber, formatPercent, timeLeft } from "../lib/format";
import type { Lang, Translations } from "../i18n/translations";

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

const ACTIONABLE_ORDER: Record<string, number> = {
  DISPATCHED: 0,
  APPROVED: 1,
  PENDING_APPROVAL: 2,
  DONOR_CONFIRMED: 3
};

export const FrontlinePage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [facilities, setFacilities] = useState<FacilityItem[]>([]);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [riskItems, setRiskItems] = useState<RiskSummaryItem[]>([]);
  const [selectedMed, setSelectedMed] = useState<string>("");
  const [selectedFac, setSelectedFac] = useState<string>("");
  const [movementType, setMovementType] = useState<"DISPENSE" | "RECEIPT" | "ADJUSTMENT">(
    "DISPENSE"
  );
  const [qty, setQty] = useState<number>(10);
  const [refId, setRefId] = useState<string>("OPD-BATCH-01");
  const [receiveQtyMap, setReceiveQtyMap] = useState<Record<string, number>>({});
  const [queueCount, setQueueCount] = useState<number>(0);
  const [unlocked, setUnlocked] = useState<boolean>(offlineQueue.isUnlocked());
  const [recoveryKeyBanner, setRecoveryKeyBanner] = useState<string | null>(null);
  const [recoveryInput, setRecoveryInput] = useState<string>("");
  const [newPassSecret, setNewPassSecret] = useState<string>("");

  const refreshData = useCallback(async () => {
    const [facs, meds, trs, qCnt, dash] = await Promise.all([
      api.getFacilities(),
      api.getMedicines(),
      api.getTransfers(lang),
      offlineQueue.countQueued().catch(() => 0),
      api.getDashboard(50).catch(() => null)
    ]);
    setFacilities(facs);
    setMedicines(meds);
    setSelectedFac((current) => current || user.facility_id || facs[0]?.id || "");
    setSelectedMed((current) => current || meds[0]?.id || "");
    setTransfers(trs);
    setQueueCount(qCnt);
    setRiskItems(dash?.items ?? []);
    setUnlocked(offlineQueue.isUnlocked());
  }, [lang, user.facility_id]);

  useEffect(() => {
    void refreshData().catch(() => {
      announce("Unable to refresh frontline data right now.");
    });
  }, [refreshData, announce]);

  const targetFacilityId = user.facility_id ?? selectedFac ?? facilities[0]?.id ?? "";
  const targetFacility = facilities.find((facility) => facility.id === targetFacilityId);

  const stockItem = useMemo(
    () =>
      riskItems.find(
        (row) => row.medicine_id === selectedMed && row.facility_id === targetFacilityId
      ) ??
      riskItems.find((row) => row.medicine_id === selectedMed) ??
      null,
    [riskItems, selectedMed, targetFacilityId]
  );

  const signedDelta = movementType === "DISPENSE" ? -Math.abs(qty) : Math.abs(qty);
  const projectedOnHand = stockItem ? stockItem.on_hand_base + signedDelta : null;

  const sortedTransfers = useMemo(
    () =>
      [...transfers].sort(
        (a, b) => (ACTIONABLE_ORDER[a.status] ?? 9) - (ACTIONABLE_ORDER[b.status] ?? 9)
      ),
    [transfers]
  );

  const handleRecordStock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetFacilityId || !selectedMed) return;
    const idemp = crypto.randomUUID();
    const payload: OfflineLedgerPayload = {
      id: crypto.randomUUID(),
      facility_id: targetFacilityId,
      medicine_id: selectedMed,
      batch_id: null,
      movement_type: movementType,
      quantity_delta_base: signedDelta,
      reference_id: refId,
      client_occurred_at: new Date().toISOString(),
      idempotency_key: idemp
    };

    if (!navigator.onLine) {
      await offlineQueue.enqueue(payload);
      setQueueCount(await offlineQueue.countQueued());
      announce("Saved offline in AES-256-GCM encrypted IndexedDB queue.");
      return;
    }

    try {
      await api.postLedgerEvent(payload, idemp);
      announce("Stock movement recorded in the immutable ledger.");
      await refreshData();
    } catch {
      await offlineQueue.enqueue(payload);
      setQueueCount(await offlineQueue.countQueued());
      announce("Network unavailable; queued securely offline.");
    }
  };

  const handleSyncOffline = async () => {
    const items = await offlineQueue.drainDecrypted();
    let synced = 0;
    for (const item of items) {
      await api.postLedgerEvent(item, item.idempotency_key);
      await offlineQueue.removeById(item.id);
      synced += 1;
    }
    setQueueCount(await offlineQueue.countQueued());
    announce(`Synced ${synced} encrypted offline records.`);
    await refreshData();
  };

  const handleRecoveryRewrap = async (e: React.FormEvent) => {
    e.preventDefault();
    await offlineQueue.unlockWithRecoveryKeyAndRewrap(recoveryInput.trim(), newPassSecret);
    setUnlocked(offlineQueue.isUnlocked());
    setRecoveryInput("");
    setNewPassSecret("");
    announce("Offline DEK unwrapped via Recovery Key and re-wrapped safely.");
  };

  return (
    <div className="page-stack">
      <FacilityInventoryManager
        user={user}
        facilities={facilities}
        medicines={medicines}
        riskItems={riskItems}
        onUpdated={refreshData}
        announce={announce}
      />
      <div className="frontline-grid">
      <div className="stack-lg">
        <section className="card" aria-labelledby="offline-status-heading">
          <div className="stock-context-head">
            <div>
              <h2 id="offline-status-heading" className="card-title">
                Offline queue
              </h2>
              <p className="card-sub">
                AES-256-GCM · queued encrypted records: <strong>{queueCount}</strong>
              </p>
            </div>
            <span className={`badge ${unlocked ? "healthy" : "warning"}`}>
              <span className="badge-dot" aria-hidden="true" />
              {unlocked ? "Unlocked" : "Locked"}
            </span>
          </div>

          <div className="field-row" style={{ marginTop: "1rem" }}>
            <button
              type="button"
              className="primary"
              onClick={() => void handleSyncOffline()}
              disabled={!unlocked || queueCount === 0}
            >
              <Icon name="refresh" size={15} />
              {t.syncQueue} ({queueCount})
            </button>
            <button
              type="button"
              onClick={async () => {
                const res = await offlineQueue.initializeOrUnlock("device-demo-key");
                setUnlocked(offlineQueue.isUnlocked());
                if (res.recoveryKey) setRecoveryKeyBanner(res.recoveryKey);
                announce("Offline queue unlocked.");
              }}
            >
              <Icon name="lock" size={15} />
              Unlock / generate key
            </button>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                offlineQueue.lock();
                setUnlocked(false);
                announce("Offline DEK zeroized in memory; queued records remain encrypted.");
              }}
            >
              <Icon name="wifi-off" size={15} />
              Lock queue
            </button>
          </div>

          {recoveryKeyBanner && (
            <div style={{ marginTop: "0.9rem" }}>
              <p className="card-sub" style={{ marginBottom: "0.35rem" }}>
                Save this 256-bit recovery key — password-reset protection
              </p>
              <code className="code-block">{recoveryKeyBanner}</code>
            </div>
          )}

          <details className="disclosure" style={{ marginTop: "0.9rem" }}>
            <summary>Recover after a password reset</summary>
            <div className="disclosure-body">
              <form onSubmit={handleRecoveryRewrap} className="stack-sm">
                <div className="field">
                  <label htmlFor="rec-key-in">Recovery key</label>
                  <input
                    id="rec-key-in"
                    value={recoveryInput}
                    onChange={(event) => setRecoveryInput(event.target.value)}
                    placeholder="Paste saved recovery key"
                  />
                </div>
                <div className="field">
                  <label htmlFor="new-pw-in">New password secret</label>
                  <input
                    id="new-pw-in"
                    type="password"
                    value={newPassSecret}
                    onChange={(event) => setNewPassSecret(event.target.value)}
                  />
                </div>
                <button type="submit">Unwrap DEK &amp; re-wrap</button>
              </form>
            </div>
          </details>
        </section>

        <section className="card solid" aria-labelledby="dispense-form-heading">
          <div className="card-header">
            <div>
              <h2 id="dispense-form-heading" className="card-title">
                Record a stock movement
              </h2>
              <p className="card-sub">
                {targetFacility
                  ? `${targetFacility.code} · ${targetFacility.name}`
                  : "Operating facility"}
              </p>
            </div>
            <span className="badge brand">
              <Icon name="frontline" size={13} />
              Immutable ledger
            </span>
          </div>

          <form onSubmit={handleRecordStock} className="form-grid">
            {!user.facility_id && facilities.length > 0 && (
              <div className="field span-2">
                <label htmlFor="fl-fac">Facility</label>
                <select
                  id="fl-fac"
                  value={targetFacilityId}
                  onChange={(event) => setSelectedFac(event.target.value)}
                >
                  {facilities.map((fac) => (
                    <option key={fac.id} value={fac.id}>
                      {fac.code} — {fac.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div className="field span-2">
              <label htmlFor="fl-med">Medicine</label>
              <select
                id="fl-med"
                value={selectedMed}
                onChange={(event) => setSelectedMed(event.target.value)}
              >
                {medicines.map((medicine) => (
                  <option key={medicine.id} value={medicine.id}>
                    {medicine.sku} — {medicine.name}
                  </option>
                ))}
              </select>
            </div>

            {stockItem && (
              <div className="stock-context span-2">
                <div className="stock-context-head">
                  <span className="stock-context-title">Current position</span>
                  <RiskBadge level={stockItem.risk_level} />
                </div>
                <div className="stock-context-grid">
                  <div className="fact">
                    <span className="fact-label">On hand</span>
                    <span className="fact-value">{formatNumber(stockItem.on_hand_base)}</span>
                  </div>
                  <div className="fact">
                    <span className="fact-label">DOS P50</span>
                    <span className="fact-value">{formatDos(stockItem.dos_p50)}</span>
                  </div>
                  <div className="fact">
                    <span className="fact-label">P10–P90</span>
                    <span className="fact-value">
                      {formatDecimal(stockItem.dos_p10)}–{formatDecimal(stockItem.dos_p90)}d
                    </span>
                  </div>
                  <div className="fact">
                    <span className="fact-label">Stockout risk</span>
                    <span className="fact-value">
                      {formatPercent(stockItem.stockout_probability)}
                    </span>
                  </div>
                </div>
                {projectedOnHand !== null && (
                  <div className={`preview-line${projectedOnHand < 0 ? " negative" : ""}`}>
                    <span>
                      Projected on-hand after this movement
                      {projectedOnHand < 0 ? " (below zero)" : ""}
                    </span>
                    <span>{formatNumber(projectedOnHand)} units</span>
                  </div>
                )}
              </div>
            )}

            <div className="field span-2">
              <span className="field-label">Movement type</span>
              <div className="segmented" role="group" aria-label="Movement type">
                {(["DISPENSE", "RECEIPT", "ADJUSTMENT"] as const).map((type) => (
                  <button
                    key={type}
                    type="button"
                    aria-pressed={movementType === type}
                    onClick={() => setMovementType(type)}
                  >
                    {type.charAt(0) + type.slice(1).toLowerCase()}
                  </button>
                ))}
              </div>
            </div>

            <div className="field">
              <label htmlFor="fl-qty">Quantity (base units)</label>
              <input
                id="fl-qty"
                type="number"
                min={1}
                max={100000}
                value={qty}
                onChange={(event) => setQty(Number(event.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="fl-ref">Reference / lot note</label>
              <input
                id="fl-ref"
                value={refId}
                onChange={(event) => setRefId(event.target.value)}
                maxLength={80}
              />
            </div>

            <div className="span-2">
              <button type="submit" className="primary frontline-action">
                <Icon name="check" size={16} />
                Record stock event
              </button>
            </div>
          </form>
        </section>
      </div>

      <section className="card solid" aria-labelledby="fl-transfers-heading">
        <div className="card-header">
          <div>
            <h2 id="fl-transfers-heading" className="card-title">
              My transfers
            </h2>
            <p className="card-sub">Confirm donor batches and receive incoming shipments.</p>
          </div>
          <span className="badge neutral">{sortedTransfers.length} active</span>
        </div>

        {sortedTransfers.length === 0 ? (
          <EmptyState
            icon="truck"
            title="No active transfers"
            text="Transfers involving your facility will appear here."
          />
        ) : (
          <div className="stack-md">
            {sortedTransfers.map((transfer) => (
              <article key={transfer.id} className="transfer-card">
                <div className="transfer-head">
                  <div className="transfer-title">
                    <span className="transfer-sku">
                      {transfer.medicine_sku} · {formatNumber(transfer.quantity_base)} units
                    </span>
                    <span className="transfer-med">
                      {transfer.from_facility_code} →{" "}
                      {transfer.to_facility_code}
                    </span>
                  </div>
                  <StatusBadge status={transfer.status} />
                </div>

                <div className="meta-row">
                  <span>
                    TTL: <strong>{timeLeft(transfer.expires_at)}</strong>
                  </span>
                  <span>
                    Received: <strong>{formatNumber(transfer.received_qty_base)}</strong>
                  </span>
                </div>

                {transfer.status === "APPROVED" && (
                  <button
                    type="button"
                    className="primary frontline-action"
                    onClick={async () => {
                      await api.donorConfirm(transfer.id);
                      announce("Donor physical batch confirmed (DONOR_CONFIRMED).");
                      await refreshData();
                    }}
                  >
                    <Icon name="check" size={16} />
                    {t.donorConfirm}
                  </button>
                )}

                {transfer.status === "DISPATCHED" && (
                  <div className="stack-sm">
                    <div className="field">
                      <label htmlFor={`recv-${transfer.id}`}>Received quantity</label>
                      <input
                        id={`recv-${transfer.id}`}
                        type="number"
                        min={0}
                        max={transfer.quantity_base}
                        value={receiveQtyMap[transfer.id] ?? transfer.quantity_base}
                        onChange={(event) =>
                          setReceiveQtyMap((map) => ({
                            ...map,
                            [transfer.id]: Number(event.target.value)
                          }))
                        }
                      />
                    </div>
                    <button
                      type="button"
                      className="primary frontline-action"
                      onClick={async () => {
                        const receivedQty = receiveQtyMap[transfer.id] ?? transfer.quantity_base;
                        await api.receiveTransfer(transfer.id, receivedQty);
                        announce(`Shipment receipt logged (${receivedQty} units).`);
                        await refreshData();
                      }}
                    >
                      <Icon name="package" size={16} />
                      {t.receive}
                    </button>
                  </div>
                )}

                {transfer.status === "PENDING_APPROVAL" && (
                  <p className="card-sub" style={{ margin: 0 }}>
                    Awaiting approver action — no physical step required yet.
                  </p>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
      </div>
    </div>
  );
};

export default FrontlinePage;
