import React, { useEffect, useState } from "react";
import {
  api,
  ApiProblemError,
  type AuthUser,
  type FacilityItem,
  type MedicineItem,
  type RiskSummaryItem
} from "../api/client";
import { Icon } from "./Icon";

interface Props {
  user: AuthUser;
  facilities: FacilityItem[];
  medicines: MedicineItem[];
  riskItems: RiskSummaryItem[];
  onUpdated: () => Promise<void>;
  announce: (msg: string) => void;
}

type EditorMode = "update" | "add_med";

/**
 * Shared inventory & master-medicine editor for Command Center and Frontline pharmacy staff.
 */
export const FacilityInventoryManager: React.FC<Props> = ({
  user,
  facilities,
  medicines,
  riskItems,
  onUpdated,
  announce
}) => {
  const [mode, setMode] = useState<EditorMode>("update");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; isError?: boolean } | null>(null);

  const [facId, setFacId] = useState<string>(user.facility_id ?? "");
  const [medId, setMedId] = useState<string>("");
  const [onHand, setOnHand] = useState<number>(100);
  const [dailyDemand, setDailyDemand] = useState<number>(10);
  const [safetyStock, setSafetyStock] = useState<number>(70);

  // Add new medicine fields
  const [newSku, setNewSku] = useState<string>("MED-D");
  const [newName, setNewName] = useState<string>("Medicine D (Amoxicillin 500mg)");
  const [baseUnit, setBaseUnit] = useState<string>("tablets");
  const [venClass, setVenClass] = useState<"V" | "E" | "N">("E");
  const [coldChain, setColdChain] = useState<boolean>(false);
  const [unitCost, setUnitCost] = useState<number>(4.5);
  const [batchNo, setBatchNo] = useState<string>("BATCH-D-01");
  const [expiryDays, setExpiryDays] = useState<number>(180);

  useEffect(() => {
    const firstId = facilities[0]?.id;
    if (!facId && (user.facility_id || firstId)) {
      setFacId(user.facility_id ?? firstId ?? "");
    }
  }, [facId, user.facility_id, facilities]);

  useEffect(() => {
    const firstMedId = medicines[0]?.id;
    if (!medId && firstMedId) {
      setMedId(firstMedId);
    }
  }, [medId, medicines]);

  useEffect(() => {
    const matched = riskItems.find(
      (item) => item.facility_id === facId && item.medicine_id === medId
    );
    if (matched) {
      setOnHand(matched.on_hand_base);
      setDailyDemand(Math.max(0.1, Number(matched.daily_demand_p50.toFixed(1))));
      setSafetyStock(Math.max(0, Math.round(matched.daily_demand_p50 * 7)));
    }
  }, [riskItems, facId, medId]);

  if (user.role === "AUDITOR" || facilities.length === 0) return null;

  const canSwitchFacility = !user.facility_id;
  const effectiveFacId = user.facility_id ?? facId;

  const handleUpdatePosition = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!effectiveFacId || !medId) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.updatePosition({
        facility_id: effectiveFacId,
        medicine_id: medId,
        on_hand_base: Math.max(0, Math.round(onHand)),
        daily_demand: Math.max(0.1, Number(dailyDemand)),
        safety_stock: Math.max(0, Math.round(safetyStock))
      });
      await onUpdated();
      const msg = `Saved ${res.facility_code} · ${res.medicine_sku}: stock ${res.on_hand_base} units, requirement ${res.daily_demand}/day, plan recomputed.`;
      setNotice({ text: msg });
      announce(msg);
    } catch (err) {
      const msg = err instanceof ApiProblemError ? err.message : "Unable to update facility stock.";
      setNotice({ text: msg, isError: true });
    } finally {
      setBusy(false);
    }
  };

  const handleCreateMedicine = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!effectiveFacId) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.createMedicine({
        sku: newSku.trim(),
        name: newName.trim(),
        base_unit: baseUnit.trim() || "tablets",
        ven_class: venClass,
        requires_cold_chain: coldChain,
        unit_cost: Math.max(0.5, Number(unitCost)),
        facility_id: effectiveFacId,
        initial_stock_base: Math.max(0, Math.round(onHand)),
        daily_demand: Math.max(0.1, Number(dailyDemand)),
        safety_stock: Math.max(0, Math.round(safetyStock)),
        batch_number: batchNo.trim() || "BATCH-01",
        expiry_days: Math.max(7, Math.round(expiryDays))
      });
      await onUpdated();
      setMedId(res.id);
      setMode("update");
      const msg = `Added ${res.sku} (${res.name}) with ${res.on_hand_base} opening units at ${res.facility_code}.`;
      setNotice({ text: msg });
      announce(msg);
    } catch (err) {
      const msg = err instanceof ApiProblemError ? err.message : "Unable to register new medicine.";
      setNotice({ text: msg, isError: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card solid" aria-labelledby="inv-mgr-heading">
      <div className="card-header">
        <div>
          <h2 id="inv-mgr-heading" className="card-title">
            Manual stock, restock &amp; new medicine setup
          </h2>
          <p className="card-sub">
            {canSwitchFacility
              ? "Update stock or daily demand for any facility (A / B / C), or register a new medicine SKU."
              : "Restock existing medicines, adjust daily requirement, or register a newly arrived medicine for your facility."}
          </p>
        </div>
        <div className="segmented" role="group" aria-label="Inventory setup mode">
          <button
            type="button"
            aria-pressed={mode === "update"}
            onClick={() => {
              setMode("update");
              setNotice(null);
            }}
          >
            Update / Restock
          </button>
          <button
            type="button"
            aria-pressed={mode === "add_med"}
            onClick={() => {
              setMode("add_med");
              setNotice(null);
            }}
          >
            + Add New Medicine
          </button>
        </div>
      </div>

      {mode === "update" ? (
        <form onSubmit={handleUpdatePosition} className="position-editor-grid">
          <div className="field">
            <label htmlFor="inv-fac">Facility</label>
            <select
              id="inv-fac"
              value={effectiveFacId}
              disabled={!canSwitchFacility}
              onChange={(event) => setFacId(event.target.value)}
            >
              {facilities.map((fac) => (
                <option key={fac.id} value={fac.id}>
                  {fac.code} — {fac.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="inv-med">Medicine</label>
            <select
              id="inv-med"
              value={medId}
              onChange={(event) => setMedId(event.target.value)}
            >
              {medicines.map((med) => (
                <option key={med.id} value={med.id}>
                  {med.sku} — {med.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="inv-stock">On-hand stock (units)</label>
            <div className="field-row">
              <input
                id="inv-stock"
                type="number"
                min={0}
                max={1000000}
                value={onHand}
                onChange={(event) => setOnHand(Number(event.target.value))}
              />
              <button
                type="button"
                className="ghost"
                onClick={() => setOnHand((cur) => cur + 50)}
                aria-label="Quick restock +50 units"
              >
                +50
              </button>
            </div>
          </div>
          <div className="field">
            <label htmlFor="inv-demand">Daily requirement (units/day)</label>
            <input
              id="inv-demand"
              type="number"
              step="0.5"
              min={0.1}
              max={100000}
              value={dailyDemand}
              onChange={(event) => setDailyDemand(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="inv-safety">Safety stock (units)</label>
            <input
              id="inv-safety"
              type="number"
              min={0}
              max={500000}
              value={safetyStock}
              onChange={(event) => setSafetyStock(Number(event.target.value))}
            />
          </div>
          <div className="field position-editor-submit">
            <button type="submit" className="primary" disabled={busy || !medId}>
              <Icon name="check" size={15} />
              {busy ? "Updating…" : "Save & Recompute"}
            </button>
          </div>
        </form>
      ) : (
        <form onSubmit={handleCreateMedicine} className="position-editor-grid">
          <div className="field">
            <label htmlFor="new-sku">Medicine SKU</label>
            <input
              id="new-sku"
              value={newSku}
              onChange={(event) => setNewSku(event.target.value)}
              placeholder="MED-D"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="new-name">Medicine Name</label>
            <input
              id="new-name"
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              placeholder="Medicine D"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="new-fac">Facility</label>
            <select
              id="new-fac"
              value={effectiveFacId}
              disabled={!canSwitchFacility}
              onChange={(event) => setFacId(event.target.value)}
            >
              {facilities.map((fac) => (
                <option key={fac.id} value={fac.id}>
                  {fac.code} — {fac.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="new-stock">Opening stock (units)</label>
            <input
              id="new-stock"
              type="number"
              min={0}
              max={1000000}
              value={onHand}
              onChange={(event) => setOnHand(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="new-demand">Daily requirement</label>
            <input
              id="new-demand"
              type="number"
              step="0.5"
              min={0.1}
              max={100000}
              value={dailyDemand}
              onChange={(event) => setDailyDemand(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="new-safety">Safety stock</label>
            <input
              id="new-safety"
              type="number"
              min={0}
              max={500000}
              value={safetyStock}
              onChange={(event) => setSafetyStock(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="new-ven">VEN Tier</label>
            <select
              id="new-ven"
              value={venClass}
              onChange={(event) => setVenClass(event.target.value as "V" | "E" | "N")}
            >
              <option value="V">V — Vital</option>
              <option value="E">E — Essential</option>
              <option value="N">N — Non-essential</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="new-unit">Base unit</label>
            <input
              id="new-unit"
              value={baseUnit}
              onChange={(event) => setBaseUnit(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="new-cost">Unit cost (INR)</label>
            <input
              id="new-cost"
              type="number"
              step="0.5"
              min={0.5}
              value={unitCost}
              onChange={(event) => setUnitCost(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="new-batch">Batch number</label>
            <input
              id="new-batch"
              value={batchNo}
              onChange={(event) => setBatchNo(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="new-exp">Shelf life (days)</label>
            <input
              id="new-exp"
              type="number"
              min={7}
              max={3650}
              value={expiryDays}
              onChange={(event) => setExpiryDays(Number(event.target.value))}
            />
          </div>
          <div className="field">
            <label htmlFor="new-cold">Cold chain required</label>
            <select
              id="new-cold"
              value={coldChain ? "yes" : "no"}
              onChange={(event) => setColdChain(event.target.value === "yes")}
            >
              <option value="no">No (Ambient 15-25C)</option>
              <option value="yes">Yes (2-8C Cold Chain)</option>
            </select>
          </div>
          <div className="field position-editor-submit">
            <button type="submit" className="primary" disabled={busy}>
              <Icon name="package" size={15} />
              {busy ? "Adding…" : "Add Medicine & Stock"}
            </button>
          </div>
        </form>
      )}

      {notice && (
        <p
          role="status"
          className={`alert-inline${notice.isError ? "" : " info"}`}
          style={{ marginTop: "0.85rem" }}
        >
          <Icon name={notice.isError ? "alert" : "check"} size={16} />
          {notice.text}
        </p>
      )}
    </section>
  );
};

export default FacilityInventoryManager;
