import React, { useEffect, useState } from "react";
import {
  api,
  ApiProblemError,
  type AuthUser,
  type TransferItem,
  type WhatIfResponse
} from "../api/client";
import type { Lang, Translations } from "../i18n/translations";

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

export const WorkbenchPage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [activeTransfer, setActiveTransfer] = useState<TransferItem | null>(null);
  const [issuedCode, setIssuedCode] = useState<string>("");
  const [stepUpInput, setStepUpInput] = useState<string>("");
  const [undoSeconds, setUndoSeconds] = useState<number>(0);

  // Break-glass dual signature modal
  const [bgTransfer, setBgTransfer] = useState<TransferItem | null>(null);
  const [bgCosignerUser, setBgCosignerUser] = useState<string>("manager_b");
  const [bgCosignerPass, setBgCosignerPass] = useState<string>("");
  const [bgReason, setBgReason] = useState<string>("");

  // Delegation
  const [delegateUser, setDelegateUser] = useState<string>("");

  // What-If Simulator (WCAG 2.5.7: slider + numeric input + -/+ step buttons)
  const [surgePct, setSurgePct] = useState<number>(50);
  const [delayDays, setDelayDays] = useState<number>(3);
  const [simResult, setSimResult] = useState<WhatIfResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadTransfers = async () => {
    const trs = await api.getTransfers(lang);
    setTransfers(trs);
  };

  useEffect(() => {
    let active = true;
    void api.getTransfers(lang).then((trs) => {
      if (active) setTransfers(trs);
    });
    return () => {
      active = false;
    };
  }, [lang]);

  useEffect(() => {
    if (undoSeconds <= 0) return;
    const timer = window.setInterval(() => {
      setUndoSeconds((s) => (s <= 1 ? 0 : s - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [undoSeconds]);

  const startReviewModal = async (tr: TransferItem) => {
    setErrorMsg(null);
    setActiveTransfer(tr);
    setUndoSeconds(30); // WCAG 3.3.4 30-second review/cancel window
    try {
      const challenge = await api.requestStepUp(tr.id);
      setIssuedCode(challenge.single_use_code);
      setStepUpInput(challenge.single_use_code);
    } catch (err) {
      if (err instanceof ApiProblemError) {
        setErrorMsg(`${err.code}: ${err.message}`);
        announce(err.message);
      }
    }
  };

  const handleConfirmApprove = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeTransfer) return;
    setErrorMsg(null);
    try {
      const res = await api.approveTransfer(activeTransfer.id, stepUpInput);
      announce(`Transfer status updated to ${res.status}.`);
      setActiveTransfer(null);
      setUndoSeconds(0);
      await loadTransfers();
    } catch (err) {
      if (err instanceof ApiProblemError) {
        setErrorMsg(`${err.code}: ${err.message}`);
      }
    }
  };

  const handleBreakGlassSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bgTransfer) return;
    setErrorMsg(null);
    try {
      await api.breakGlassApprove(bgTransfer.id, bgCosignerUser, bgCosignerPass, bgReason);
      announce("Break-glass dual-signature override recorded (CRITICAL audit logged).");
      setBgTransfer(null);
      setBgCosignerPass("");
      setBgReason("");
      await loadTransfers();
    } catch (err) {
      if (err instanceof ApiProblemError) {
        setErrorMsg(`${err.code}: ${err.message}`);
      }
    }
  };

  const handleRunWhatIf = async () => {
    setErrorMsg(null);
    try {
      const res = await api.runWhatIf(surgePct, delayDays);
      setSimResult(res);
      announce(`What-If simulation updated (+${surgePct}% demand, +${delayDays}d delay).`);
    } catch (err) {
      if (err instanceof ApiProblemError) {
        setErrorMsg(`${err.code}: ${err.message}`);
      }
    }
  };

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      {errorMsg && (
        <div
          role="alert"
          className="card"
          style={{ borderColor: "var(--crit-fg)", color: "var(--crit-fg)" }}
        >
          {errorMsg}
        </div>
      )}

      <section className="card" aria-labelledby="approval-queue-heading">
        <h2 id="approval-queue-heading" style={{ marginTop: 0 }}>
          Pending Approvals &amp; Governance Workbench
        </h2>
        <div style={{ display: "grid", gap: "0.75rem" }}>
          {transfers
            .filter((tr) => tr.status === "PENDING_APPROVAL")
            .map((tr) => (
              <article key={tr.id} className="card">
                <p style={{ margin: "0 0 0.5rem" }}>
                  <strong>
                    {tr.medicine_sku}: {tr.quantity_base} units ({tr.from_facility_code} &rarr;{" "}
                    {tr.to_facility_code})
                  </strong>
                </p>
                <p style={{ margin: "0 0 0.5rem" }}>{tr.narrative}</p>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="primary"
                    onClick={() => void startReviewModal(tr)}
                  >
                    {t.approveStepUp}
                  </button>
                  <button type="button" onClick={() => setBgTransfer(tr)}>
                    {t.breakGlass}
                  </button>
                </div>
              </article>
            ))}
        </div>

        {user.role === "REGIONAL_APPROVER" && (
          <div style={{ marginTop: "1rem", display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <label htmlFor="del-user" style={{ alignSelf: "center" }}>
              Out-of-Office Delegate Username:
            </label>
            <input
              id="del-user"
              value={delegateUser}
              onChange={(e) => setDelegateUser(e.target.value)}
              placeholder="e.g. approver_backup"
            />
            <button
              type="button"
              onClick={async () => {
                await api.setDelegation(delegateUser || null);
                announce("Delegation updated (SoD preserved).");
              }}
            >
              Update Delegation
            </button>
          </div>
        )}
      </section>

      <section className="card" aria-labelledby="whatif-heading">
        <h2 id="whatif-heading" style={{ marginTop: 0 }}>
          {t.whatIfTitle}
        </h2>
        <div style={{ display: "grid", gap: "0.9rem", maxWidth: 640 }}>
          <div>
            <label htmlFor="surge-num">{t.surgeLabel}</label>
            <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
              <button
                type="button"
                aria-label="Decrease surge by 10 percent"
                onClick={() => setSurgePct((v) => Math.max(-50, v - 10))}
              >
                -10%
              </button>
              <input
                aria-label={t.surgeLabel}
                aria-valuetext={`${surgePct} percent`}
                type="range"
                min={-50}
                max={200}
                step={5}
                value={surgePct}
                onChange={(e) => setSurgePct(Number(e.target.value))}
              />
              <input
                id="surge-num"
                type="number"
                min={-50}
                max={200}
                value={surgePct}
                onChange={(e) => setSurgePct(Number(e.target.value))}
                style={{ width: 90 }}
              />
              <button
                type="button"
                aria-label="Increase surge by 10 percent"
                onClick={() => setSurgePct((v) => Math.min(200, v + 10))}
              >
                +10%
              </button>
            </div>
          </div>

          <div>
            <label htmlFor="delay-num">{t.delayLabel}</label>
            <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
              <button
                type="button"
                aria-label="Decrease delay by 1 day"
                onClick={() => setDelayDays((v) => Math.max(0, v - 1))}
              >
                -1d
              </button>
              <input
                aria-label={t.delayLabel}
                aria-valuetext={`${delayDays} days`}
                type="range"
                min={0}
                max={14}
                step={1}
                value={delayDays}
                onChange={(e) => setDelayDays(Number(e.target.value))}
              />
              <input
                id="delay-num"
                type="number"
                min={0}
                max={14}
                value={delayDays}
                onChange={(e) => setDelayDays(Number(e.target.value))}
                style={{ width: 90 }}
              />
              <button
                type="button"
                aria-label="Increase delay by 1 day"
                onClick={() => setDelayDays((v) => Math.min(14, v + 1))}
              >
                +1d
              </button>
            </div>
          </div>

          <div>
            <button type="button" className="primary" onClick={() => void handleRunWhatIf()}>
              {t.runSimulation}
            </button>
          </div>
        </div>

        {simResult && (
          <div className="table-scroll" style={{ marginTop: "1rem" }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">Facility</th>
                  <th scope="col">Medicine</th>
                  <th scope="col">Baseline DOS</th>
                  <th scope="col">Simulated DOS</th>
                  <th scope="col">Safety Stock (Base &rarr; Sim)</th>
                </tr>
              </thead>
              <tbody>
                {simResult.impacts.map((imp) => (
                  <tr key={`${imp.facility_code}-${imp.medicine_sku}`}>
                    <td>{imp.facility_code}</td>
                    <td>{imp.medicine_sku}</td>
                    <td>{imp.baseline_dos.toFixed(1)}d</td>
                    <td>{imp.simulated_dos.toFixed(1)}d</td>
                    <td>
                      {imp.baseline_safety_stock} &rarr; {imp.simulated_safety_stock}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {activeTransfer && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="rev-title">
          <div className="modal-panel">
            <h2 id="rev-title">Review Before Approval (30s Cancel Window)</h2>
            <p>
              Approving <strong>{activeTransfer.quantity_base} units</strong> of{" "}
              <strong>{activeTransfer.medicine_sku}</strong> ({activeTransfer.from_facility_code}{" "}
              &rarr; {activeTransfer.to_facility_code}).
            </p>
            {issuedCode && (
              <p role="status">
                In-App Proposal-Bound Single-Use Code (Erratum #4): <code>{issuedCode}</code>
              </p>
            )}
            <p>
              Cancel / Undo window active: <strong>{undoSeconds}s</strong>
            </p>
            <form onSubmit={handleConfirmApprove} style={{ display: "grid", gap: "0.65rem" }}>
              <label htmlFor="otp-code">Single-Use Approval Code</label>
              <input
                id="otp-code"
                autoComplete="one-time-code"
                value={stepUpInput}
                onChange={(e) => setStepUpInput(e.target.value)}
                required
              />
              <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                <button type="submit" className="primary">
                  Confirm Step-Up Approval
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setActiveTransfer(null);
                    setUndoSeconds(0);
                  }}
                >
                  Cancel / Undo
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {bgTransfer && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="bg-title">
          <div className="modal-panel">
            <h2 id="bg-title">Break-Glass Dual-Signature Override</h2>
            <p>
              Restricted to <code>FACILITY_MANAGER</code> + <code>REGIONAL_APPROVER</code> only
              (ADMIN excluded; audited at CRITICAL severity).
            </p>
            <form onSubmit={handleBreakGlassSubmit} style={{ display: "grid", gap: "0.65rem" }}>
              <label htmlFor="bg-user">Co-Signer Username</label>
              <input
                id="bg-user"
                value={bgCosignerUser}
                onChange={(e) => setBgCosignerUser(e.target.value)}
                required
              />
              <label htmlFor="bg-pass">Co-Signer Password</label>
              <input
                id="bg-pass"
                type="password"
                value={bgCosignerPass}
                onChange={(e) => setBgCosignerPass(e.target.value)}
                required
              />
              <label htmlFor="bg-reason">Clinical Emergency Reason (min 10 chars)</label>
              <textarea
                id="bg-reason"
                rows={3}
                value={bgReason}
                onChange={(e) => setBgReason(e.target.value)}
                required
              />
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button type="submit" className="primary">
                  Execute Break-Glass Override
                </button>
                <button type="button" onClick={() => setBgTransfer(null)}>
                  Cancel
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

export default WorkbenchPage;
