import React, { useEffect, useState } from "react";
import { api, type AuthUser, type FacilityItem, type MedicineItem, type TransferItem } from "../api/client";
import { offlineQueue, type OfflineLedgerPayload } from "../crypto/offlineQueue";
import type { Lang, Translations } from "../i18n/translations";

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

export const FrontlinePage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [facilities, setFacilities] = useState<FacilityItem[]>([]);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [selectedMed, setSelectedMed] = useState<string>("");
  const [movementType, setMovementType] = useState<"DISPENSE" | "RECEIPT" | "ADJUSTMENT">("DISPENSE");
  const [qty, setQty] = useState<number>(10);
  const [refId, setRefId] = useState<string>("OPD-BATCH-01");
  const [receiveQtyMap, setReceiveQtyMap] = useState<Record<string, number>>({});
  const [queueCount, setQueueCount] = useState<number>(0);
  const [unlocked, setUnlocked] = useState<boolean>(offlineQueue.isUnlocked());
  const [recoveryKeyBanner, setRecoveryKeyBanner] = useState<string | null>(null);
  const [recoveryInput, setRecoveryInput] = useState<string>("");
  const [newPassSecret, setNewPassSecret] = useState<string>("");

  const refreshData = async () => {
    const [facs, meds, trs, qCnt] = await Promise.all([
      api.getFacilities(),
      api.getMedicines(),
      api.getTransfers(lang),
      offlineQueue.countQueued().catch(() => 0)
    ]);
    setFacilities(facs);
    setMedicines(meds);
    if (!selectedMed && meds[0]) setSelectedMed(meds[0].id);
    setTransfers(trs);
    setQueueCount(qCnt);
    setUnlocked(offlineQueue.isUnlocked());
  };

  useEffect(() => {
    void refreshData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);

  const targetFacilityId = user.facility_id ?? facilities[0]?.id ?? "";

  const handleRecordStock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetFacilityId || !selectedMed) return;
    const signedDelta = movementType === "DISPENSE" ? -Math.abs(qty) : Math.abs(qty);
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
      announce("Stock movement recorded in immutable ledger.");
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
    <div style={{ display: "grid", gap: "1rem" }}>
      <section className="card" aria-labelledby="offline-status-heading">
        <h2 id="offline-status-heading" style={{ marginTop: 0 }}>
          {unlocked ? t.offlineUnlocked : t.offlineLocked}
        </h2>
        <p>
          Queued encrypted offline records: <strong>{queueCount}</strong>
        </p>
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className="primary"
            onClick={() => void handleSyncOffline()}
            disabled={!unlocked || queueCount === 0}
          >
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
            Unlock / Generate Device Recovery Key
          </button>
          <button
            type="button"
            onClick={() => {
              offlineQueue.lock();
              setUnlocked(false);
              announce("Offline DEK zeroized in memory; queued records remain encrypted.");
            }}
          >
            Lock Queue (Idle Zeroize)
          </button>
        </div>

        {recoveryKeyBanner && (
          <p role="status" style={{ marginTop: "0.75rem" }}>
            <strong>Save this 256-bit Recovery Key (Erratum #7 password-reset protection):</strong>{" "}
            <code>{recoveryKeyBanner}</code>
          </p>
        )}

        {!unlocked && (
          <form onSubmit={handleRecoveryRewrap} style={{ marginTop: "0.75rem", display: "grid", gap: "0.5rem" }}>
            <label htmlFor="rec-key-in">Recovery Key (after password reset)</label>
            <input
              id="rec-key-in"
              value={recoveryInput}
              onChange={(e) => setRecoveryInput(e.target.value)}
              placeholder="Paste saved recovery key"
            />
            <label htmlFor="new-pw-in">New Password Secret</label>
            <input
              id="new-pw-in"
              type="password"
              value={newPassSecret}
              onChange={(e) => setNewPassSecret(e.target.value)}
            />
            <button type="submit">Unwrap DEK &amp; Re-wrap</button>
          </form>
        )}
      </section>

      <section className="card" aria-labelledby="dispense-form-heading">
        <h2 id="dispense-form-heading" style={{ marginTop: 0 }}>
          1. Record Dispensing / Stock Count
        </h2>
        <form onSubmit={handleRecordStock} style={{ display: "grid", gap: "0.75rem" }}>
          <div>
            <label htmlFor="fl-med">Medicine</label>
            <br />
            <select
              id="fl-med"
              value={selectedMed}
              onChange={(e) => setSelectedMed(e.target.value)}
            >
              {medicines.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.sku} — {m.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="fl-mtype">Movement Type</label>
            <br />
            <select
              id="fl-mtype"
              value={movementType}
              onChange={(e) =>
                setMovementType(e.target.value as "DISPENSE" | "RECEIPT" | "ADJUSTMENT")
              }
            >
              <option value="DISPENSE">DISPENSE</option>
              <option value="RECEIPT">RECEIPT</option>
              <option value="ADJUSTMENT">ADJUSTMENT</option>
            </select>
          </div>
          <div>
            <label htmlFor="fl-qty">Quantity (Base Units)</label>
            <br />
            <input
              id="fl-qty"
              type="number"
              min={1}
              max={100000}
              value={qty}
              onChange={(e) => setQty(Number(e.target.value))}
            />
          </div>
          <div>
            <label htmlFor="fl-ref">Reference / Lot Note</label>
            <br />
            <input
              id="fl-ref"
              value={refId}
              onChange={(e) => setRefId(e.target.value)}
              maxLength={80}
            />
          </div>
          <button type="submit" className="primary frontline-action">
            Record Stock Event
          </button>
        </form>
      </section>

      <section className="card" aria-labelledby="fl-transfers-heading">
        <h2 id="fl-transfers-heading" style={{ marginTop: 0 }}>
          2. Verify Physical Shelf (Donor) &amp; 3. Receive Shipment
        </h2>
        {transfers.length === 0 ? (
          <p>No active transfers for your facility.</p>
        ) : (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            {transfers.map((tr) => (
              <article key={tr.id} className="card">
                <p style={{ margin: "0 0 0.4rem" }}>
                  <strong>
                    {tr.medicine_sku} ({tr.quantity_base} units)
                  </strong>{" "}
                  | {tr.from_facility_code} &rarr; {tr.to_facility_code} | Status:{" "}
                  <strong>{tr.status}</strong>
                </p>
                {tr.status === "APPROVED" && (
                  <button
                    type="button"
                    className="primary frontline-action"
                    onClick={async () => {
                      await api.donorConfirm(tr.id);
                      announce("Donor physical batch confirmed (DONOR_CONFIRMED).");
                      await refreshData();
                    }}
                  >
                    {t.donorConfirm}
                  </button>
                )}
                {tr.status === "DISPATCHED" && (
                  <div style={{ display: "grid", gap: "0.5rem" }}>
                    <label htmlFor={`recv-${tr.id}`}>Received Quantity</label>
                    <input
                      id={`recv-${tr.id}`}
                      type="number"
                      min={0}
                      max={tr.quantity_base}
                      value={receiveQtyMap[tr.id] ?? tr.quantity_base}
                      onChange={(e) =>
                        setReceiveQtyMap((m) => ({ ...m, [tr.id]: Number(e.target.value) }))
                      }
                    />
                    <button
                      type="button"
                      className="primary frontline-action"
                      onClick={async () => {
                        const rQty = receiveQtyMap[tr.id] ?? tr.quantity_base;
                        await api.receiveTransfer(tr.id, rQty);
                        announce(`Shipment receipt logged (${rQty} units).`);
                        await refreshData();
                      }}
                    >
                      {t.receive}
                    </button>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};

export default FrontlinePage;
