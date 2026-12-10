import React, { useEffect, useMemo, useState } from "react";
import {
  api,
  ApiProblemError,
  type AuthUser,
  type TransferItem,
  type WhatIfResponse
} from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { Icon } from "../components/Icon";
import { StatusBadge } from "../components/StatusBadge";
import { TransferCard } from "../components/TransferCard";
import { formatDecimal, formatNumber, timeLeft, transferFacts } from "../lib/format";
import type { Lang, Translations } from "../i18n/translations";

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

type SortKey = "expiry" | "quantity";

export const WorkbenchPage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [activeTransfer, setActiveTransfer] = useState<TransferItem | null>(null);
  const [issuedCode, setIssuedCode] = useState<string>("");
  const [stepUpInput, setStepUpInput] = useState<string>("");
  const [undoSeconds, setUndoSeconds] = useState<number>(0);
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("expiry");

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
  const [simBusy, setSimBusy] = useState(false);

  const loadTransfers = async () => {
    const trs = await api.getTransfers(lang);
    setTransfers(trs);
  };

  useEffect(() => {
    let active = true;
    void api
      .getTransfers(lang)
      .then((trs) => {
        if (active) setTransfers(trs);
      })
      .catch(() => {
        if (active) setErrorMsg("Unable to load the approval queue.");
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

  useEffect(() => {
    if (!activeTransfer && !bgTransfer) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setActiveTransfer(null);
      setUndoSeconds(0);
      setBgTransfer(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeTransfer, bgTransfer]);

  const pending = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const rows = transfers
      .filter((transfer) => transfer.status === "PENDING_APPROVAL")
      .filter((transfer) =>
        needle.length === 0
          ? true
          : [
              transfer.medicine_sku,
              transfer.medicine_name,
              transfer.from_facility_code,
              transfer.to_facility_code
            ]
              .join(" ")
              .toLowerCase()
              .includes(needle)
      );

    return [...rows].sort((a, b) => {
      if (sortKey === "quantity") return b.quantity_base - a.quantity_base;
      return new Date(a.expires_at ?? 0).getTime() - new Date(b.expires_at ?? 0).getTime();
    });
  }, [transfers, query, sortKey]);

  const startReviewModal = async (tr: TransferItem) => {
    setErrorMsg(null);
    setActiveTransfer(tr);
    setUndoSeconds(30);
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
    setSimBusy(true);
    try {
      const res = await api.runWhatIf(surgePct, delayDays);
      setSimResult(res);
      announce(`What-If updated (+${surgePct}% demand, +${delayDays}d delay).`);
    } catch (err) {
      if (err instanceof ApiProblemError) {
        setErrorMsg(`${err.code}: ${err.message}`);
      }
    } finally {
      setSimBusy(false);
    }
  };

  const reviewFacts = activeTransfer ? transferFacts(activeTransfer) : null;

  const simSummary = useMemo(() => {
    if (!simResult || simResult.impacts.length === 0) return null;
    const lowest = Math.min(...simResult.impacts.map((row) => row.simulated_dos));
    const largestDrop = Math.max(
      ...simResult.impacts.map((row) => Math.max(0, row.baseline_dos - row.simulated_dos))
    );
    const stockIncrease = simResult.impacts.reduce(
      (sum, row) => sum + Math.max(0, row.simulated_safety_stock - row.baseline_safety_stock),
      0
    );
    return { lowest, largestDrop, stockIncrease };
  }, [simResult]);

  return (
    <div className="page-stack">
      {errorMsg && (
        <p role="alert" className="alert-inline">
          <Icon name="alert" size={16} />
          {errorMsg}
        </p>
      )}

      <section className="card solid" aria-labelledby="approval-queue-heading">
        <div className="card-header">
          <div>
            <h2 id="approval-queue-heading" className="card-title">
              Pending approvals
            </h2>
            <p className="card-sub">
              Governance workbench · proposer and approver must be different people.
            </p>
          </div>
          <div className="toolbar">
            <label className="search-box">
              <Icon name="search" size={15} />
              <span className="sr-only">Search pending approvals</span>
              <input
                type="search"
                placeholder="Search medicine or facility"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <select
              aria-label="Sort pending approvals"
              value={sortKey}
              onChange={(event) => setSortKey(event.target.value as SortKey)}
            >
              <option value="expiry">Sort: soonest TTL</option>
              <option value="quantity">Sort: largest quantity</option>
            </select>
            <span className="badge warning">
              <span className="badge-dot" aria-hidden="true" />
              {pending.length} awaiting
            </span>
          </div>
        </div>

        {pending.length === 0 ? (
          <EmptyState
            icon="approvals"
            title="Approval queue is clear"
            text="New proposals appear here after a recompute or fixture switch."
          />
        ) : (
          <div className="transfer-grid">
            {pending.map((tr) => (
              <TransferCard
                key={tr.id}
                transfer={tr}
                actions={
                  <>
                    <button
                      type="button"
                      className="primary"
                      onClick={() => void startReviewModal(tr)}
                    >
                      <Icon name="shield" size={15} />
                      {t.approveStepUp}
                    </button>
                    <button type="button" className="danger" onClick={() => setBgTransfer(tr)}>
                      <Icon name="alert" size={15} />
                      {t.breakGlass}
                    </button>
                  </>
                }
              />
            ))}
          </div>
        )}

        {user.role === "REGIONAL_APPROVER" && (
          <div className="stock-context" style={{ marginTop: "1.25rem" }}>
            <div className="stock-context-head">
              <span className="stock-context-title">Out-of-office delegation</span>
              <span className="badge neutral">SoD preserved</span>
            </div>
            <p className="card-sub" style={{ margin: 0 }}>
              Delegates can act on your behalf but cannot approve proposals you created.
            </p>
            <div className="field-row">
              <input
                id="del-user"
                aria-label="Out-of-office delegate username"
                value={delegateUser}
                onChange={(event) => setDelegateUser(event.target.value)}
                placeholder="e.g. approver_backup"
              />
              <button
                type="button"
                onClick={async () => {
                  await api.setDelegation(delegateUser || null);
                  announce("Delegation updated (SoD preserved).");
                }}
              >
                Update delegation
              </button>
            </div>
          </div>
        )}
      </section>

      <section className="card" aria-labelledby="whatif-heading">
        <div className="card-header">
          <div>
            <h2 id="whatif-heading" className="card-title">
              {t.whatIfTitle}
            </h2>
            <p className="card-sub">
              Counterfactual stress test — nothing is written to stock or proposals.
            </p>
          </div>
          <span className="badge info">
            <Icon name="sparkles" size={13} />
            Stateless
          </span>
        </div>

        <div className="whatif-grid">
          <div className="stack-md">
            <div className="slider-row">
              <label htmlFor="surge-num">{t.surgeLabel}</label>
              <div className="slider-controls">
                <button
                  type="button"
                  aria-label="Decrease surge by 10 percent"
                  onClick={() => setSurgePct((v) => Math.max(-50, v - 10))}
                >
                  −10%
                </button>
                <input
                  aria-label={t.surgeLabel}
                  aria-valuetext={`${surgePct} percent`}
                  type="range"
                  min={-50}
                  max={200}
                  step={5}
                  value={surgePct}
                  onChange={(event) => setSurgePct(Number(event.target.value))}
                />
                <input
                  id="surge-num"
                  type="number"
                  min={-50}
                  max={200}
                  value={surgePct}
                  onChange={(event) => setSurgePct(Number(event.target.value))}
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

            <div className="slider-row">
              <label htmlFor="delay-num">{t.delayLabel}</label>
              <div className="slider-controls">
                <button
                  type="button"
                  aria-label="Decrease delay by 1 day"
                  onClick={() => setDelayDays((v) => Math.max(0, v - 1))}
                >
                  −1d
                </button>
                <input
                  aria-label={t.delayLabel}
                  aria-valuetext={`${delayDays} days`}
                  type="range"
                  min={0}
                  max={14}
                  step={1}
                  value={delayDays}
                  onChange={(event) => setDelayDays(Number(event.target.value))}
                />
                <input
                  id="delay-num"
                  type="number"
                  min={0}
                  max={14}
                  value={delayDays}
                  onChange={(event) => setDelayDays(Number(event.target.value))}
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
              <button
                type="button"
                className="primary"
                disabled={simBusy}
                onClick={() => void handleRunWhatIf()}
              >
                <Icon name="sparkles" size={15} />
                {t.runSimulation}
              </button>
            </div>
          </div>

          <div>
            {!simResult || !simSummary ? (
              <div className="empty-state" style={{ padding: "1.5rem 1rem" }}>
                <span className="empty-icon" aria-hidden="true">
                  <Icon name="trending-down" size={21} />
                </span>
                <p className="empty-title">No simulation yet</p>
                <p className="empty-text">
                  Set a demand surge and lead-time delay, then run the simulation to see the
                  before / after impact.
                </p>
              </div>
            ) : (
              <div className="stack-md">
                <div className="delta-grid">
                  <div className="delta-card">
                    <span className="delta-label">Affected series</span>
                    <span className="delta-value">{formatNumber(simResult.impacts.length)}</span>
                    <span className="delta-note">Facility × medicine pairs</span>
                  </div>
                  <div className="delta-card">
                    <span className="delta-label">Lowest simulated DOS</span>
                    <span className="delta-value down">{formatDecimal(simSummary.lowest)}d</span>
                    <span className="delta-note">Worst-case days of supply</span>
                  </div>
                  <div className="delta-card">
                    <span className="delta-label">Largest DOS drop</span>
                    <span className="delta-value down">−{formatDecimal(simSummary.largestDrop)}d</span>
                    <span className="delta-note">Versus baseline</span>
                  </div>
                  <div className="delta-card">
                    <span className="delta-label">Safety stock added</span>
                    <span className="delta-value up">
                      +{formatNumber(simSummary.stockIncrease)}
                    </span>
                    <span className="delta-note">Base units across series</span>
                  </div>
                </div>

                <div
                  className="table-scroll"
                  role="region"
                  aria-label="Simulated crisis impact table"
                >
                  <table>
                    <caption>
                      Simulated impact for +{simResult.outbreak_surge_pct}% demand and +
                      {simResult.lead_time_delay_days} day lead time
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Facility</th>
                        <th scope="col">Medicine</th>
                        <th scope="col">Baseline DOS</th>
                        <th scope="col">Simulated DOS</th>
                        <th scope="col">Safety stock</th>
                      </tr>
                    </thead>
                    <tbody>
                      {simResult.impacts.map((impact) => (
                        <tr key={`${impact.facility_code}-${impact.medicine_sku}`}>
                          <td>{impact.facility_code}</td>
                          <td>{impact.medicine_sku}</td>
                          <td className="num">{formatDecimal(impact.baseline_dos)}d</td>
                          <td className="num">
                            <strong>{formatDecimal(impact.simulated_dos)}d</strong>
                          </td>
                          <td className="num">
                            {formatNumber(impact.baseline_safety_stock)} →{" "}
                            {formatNumber(impact.simulated_safety_stock)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {simResult.simulated_transfers.length > 0 && (
                  <div className="stack-sm">
                    <span className="delta-label">Simulated reallocations</span>
                    {simResult.simulated_transfers.map((transfer, index) => (
                      <div className="preview-line" key={`${transfer.medicine_sku}-${index}`}>
                        <span>
                          {transfer.medicine_sku} · {transfer.from} → {transfer.via ?? ""}
                          {transfer.via ? " → " : ""}
                          {transfer.to}
                        </span>
                        <span>{formatNumber(transfer.quantity_base)} units</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </section>

      {activeTransfer && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="rev-title">
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="rev-title">Review before approval</h2>
                <p className="card-sub">30-second review and cancel window is active.</p>
              </div>
              <button
                type="button"
                className="icon-btn ghost"
                aria-label="Close review dialog"
                onClick={() => {
                  setActiveTransfer(null);
                  setUndoSeconds(0);
                }}
              >
                <Icon name="close" size={18} />
              </button>
            </div>
            <div className="modal-body">
              <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                <div className="transfer-title">
                  <span className="transfer-sku">
                    {activeTransfer.medicine_sku} · {activeTransfer.quantity_base} units
                  </span>
                  <span className="transfer-med">{activeTransfer.medicine_name}</span>
                </div>
                <StatusBadge status={activeTransfer.status} />
              </div>

              <div className="fact-grid">
                <div className="fact">
                  <span className="fact-label">Route</span>
                  <span className="fact-value">
                    {activeTransfer.from_facility_code} → {activeTransfer.to_facility_code}
                  </span>
                </div>
                <div className="fact">
                  <span className="fact-label">Quantity</span>
                  <span className="fact-value">{reviewFacts?.quantity}</span>
                </div>
                <div className="fact">
                  <span className="fact-label">Batch</span>
                  <span className="fact-value">{reviewFacts?.batch}</span>
                </div>
                <div className="fact">
                  <span className="fact-label">TTL</span>
                  <span className="fact-value">{timeLeft(activeTransfer.expires_at)}</span>
                </div>
              </div>

              {issuedCode && (
                <div>
                  <p className="card-sub" style={{ marginBottom: "0.35rem" }}>
                    Proposal-bound single-use approval code
                  </p>
                  <code className="code-block">{issuedCode}</code>
                </div>
              )}

              <p className="alert-inline info" style={{ margin: 0 }}>
                <Icon name="clock" size={16} />
                Cancel / undo window: {undoSeconds}s remaining. Approving records the decision in
                the immutable audit trail.
              </p>

              <form onSubmit={handleConfirmApprove} id="step-up-form">
                <div className="field">
                  <label htmlFor="otp-code">Single-use approval code</label>
                  <input
                    id="otp-code"
                    autoComplete="one-time-code"
                    value={stepUpInput}
                    onChange={(event) => setStepUpInput(event.target.value)}
                    required
                  />
                </div>
              </form>
            </div>
            <div className="modal-footer">
              <button
                type="button"
                onClick={() => {
                  setActiveTransfer(null);
                  setUndoSeconds(0);
                }}
              >
                Cancel / undo
              </button>
              <button type="submit" form="step-up-form" className="primary">
                <Icon name="check" size={15} />
                Confirm step-up approval
              </button>
            </div>
          </div>
        </div>
      )}

      {bgTransfer && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="bg-title">
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="bg-title">Break-glass dual signature</h2>
                <p className="card-sub">
                  Restricted to facility manager + regional approver. Admin is excluded.
                </p>
              </div>
              <button
                type="button"
                className="icon-btn ghost"
                aria-label="Close break-glass dialog"
                onClick={() => setBgTransfer(null)}
              >
                <Icon name="close" size={18} />
              </button>
            </div>
            <form onSubmit={handleBreakGlassSubmit} id="break-glass-form">
              <div className="modal-body">
                <p className="alert-inline" style={{ margin: 0 }}>
                  <Icon name="alert" size={16} />
                  This override is audited at CRITICAL severity and escalated within 24 hours.
                </p>

                <div className="fact-grid">
                  <div className="fact">
                    <span className="fact-label">Medicine</span>
                    <span className="fact-value">{bgTransfer.medicine_sku}</span>
                  </div>
                  <div className="fact">
                    <span className="fact-label">Quantity</span>
                    <span className="fact-value">{formatNumber(bgTransfer.quantity_base)} units</span>
                  </div>
                  <div className="fact">
                    <span className="fact-label">Route</span>
                    <span className="fact-value">
                      {bgTransfer.from_facility_code} → {bgTransfer.to_facility_code}
                    </span>
                  </div>
                </div>

                <div className="field">
                  <label htmlFor="bg-user">Co-signer username</label>
                  <input
                    id="bg-user"
                    value={bgCosignerUser}
                    onChange={(event) => setBgCosignerUser(event.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="bg-pass">Co-signer password</label>
                  <input
                    id="bg-pass"
                    type="password"
                    value={bgCosignerPass}
                    onChange={(event) => setBgCosignerPass(event.target.value)}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="bg-reason">Clinical emergency reason (min 10 characters)</label>
                  <textarea
                    id="bg-reason"
                    rows={3}
                    value={bgReason}
                    onChange={(event) => setBgReason(event.target.value)}
                    required
                  />
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" onClick={() => setBgTransfer(null)}>
                  Cancel
                </button>
                <button type="submit" className="danger">
                  <Icon name="alert" size={15} />
                  Execute break-glass override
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
