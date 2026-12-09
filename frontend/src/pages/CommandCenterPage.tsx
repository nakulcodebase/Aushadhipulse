import React, { Suspense, lazy, useEffect, useState } from "react";
import {
  api,
  type AuthUser,
  type DashboardSummary,
  type ProcurementItem,
  type TransferItem
} from "../api/client";
import type { Lang, Translations } from "../i18n/translations";

const ForecastChartAndTable = lazy(() => import("../components/ForecastChartAndTable"));

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

export const CommandCenterPage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [procurement, setProcurement] = useState<ProcurementItem[]>([]);
  const [auditResult, setAuditResult] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadAll = async () => {
    const [sum, trs, procs] = await Promise.all([
      api.getDashboard(50),
      api.getTransfers(lang),
      api.getProcurement()
    ]);
    setSummary(sum);
    setTransfers(trs);
    setProcurement(procs);
  };

  useEffect(() => {
    void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang]);

  const handleFixtureSwitch = async (fixtureId: string) => {
    setBusy(true);
    try {
      await api.activateFixture(fixtureId);
      await loadAll();
      announce(`Switched active fixture to ${fixtureId}.`);
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadPdf = async (transferId: string) => {
    const blob = await api.fetchTransferPdf(transferId);
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener,noreferrer");
  };

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <section className="card" aria-labelledby="fixture-switch-heading">
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.75rem",
            alignItems: "center",
            justifyContent: "space-between"
          }}
        >
          <div>
            <h2 id="fixture-switch-heading" style={{ margin: 0, fontSize: "1.05rem" }}>
              {t.fixtureLabel}:{" "}
              <code>{summary?.fixture_id ?? "operational_multibatch"}</code>
            </h2>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleFixtureSwitch("problem_statement_xyz")}
              aria-pressed={summary?.fixture_id === "problem_statement_xyz"}
            >
              {t.fixtureA}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleFixtureSwitch("operational_multibatch")}
              aria-pressed={summary?.fixture_id === "operational_multibatch"}
            >
              {t.fixtureB}
            </button>
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await api.recompute();
                  await loadAll();
                  announce("Intelligence recompute completed.");
                } finally {
                  setBusy(false);
                }
              }}
            >
              {t.recompute}
            </button>
            {(user.role === "AUDITOR" || user.role === "ADMIN") && (
              <button
                type="button"
                onClick={async () => {
                  const res = await api.verifyAudit();
                  const msg = res.valid
                    ? `Audit Chain VERIFIED (${res.entries_verified} entries, Ed25519 OK)`
                    : `AUDIT TAMPER ALERT: ${res.failure_code}`;
                  setAuditResult(msg);
                  announce(msg);
                }}
              >
                {t.verifyAudit}
              </button>
            )}
          </div>
        </div>
        {auditResult && (
          <p role="status" style={{ marginTop: "0.6rem", fontWeight: 700 }}>
            {auditResult}
          </p>
        )}
      </section>

      {summary && (
        <section className="grid-kpis" aria-label="Key Supply Indicators">
          <div className="card">
            <div>{t.kpiCritical}</div>
            <strong style={{ fontSize: "1.6rem" }}>{summary.kpis.critical_series_count}</strong>
          </div>
          <div className="card">
            <div>{t.kpiWastage}</div>
            <strong style={{ fontSize: "1.6rem" }}>
              &#8377;{summary.kpis.projected_wastage_inr.toFixed(0)}
            </strong>
          </div>
          <div className="card">
            <div>{t.kpiPending}</div>
            <strong style={{ fontSize: "1.6rem" }}>{summary.kpis.pending_transfers_count}</strong>
          </div>
          <div className="card">
            <div>{t.kpiSavings}</div>
            <strong style={{ fontSize: "1.6rem" }}>
              &#8377;{summary.kpis.procurement_savings_inr.toFixed(0)}
            </strong>
          </div>
        </section>
      )}

      {summary && (
        <Suspense fallback={<div className="card">Loading stockout visualization...</div>}>
          <ForecastChartAndTable items={summary.items} t={t} />
        </Suspense>
      )}

      <section className="card" aria-labelledby="transfer-cards-heading">
        <h2 id="transfer-cards-heading" style={{ marginTop: 0 }}>
          Actionable Redistribution Proposals (With Grounded Explanations)
        </h2>
        <div style={{ display: "grid", gap: "0.75rem" }}>
          {transfers.map((tr) => (
            <article key={tr.id} className="card">
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  justifyContent: "space-between",
                  gap: "0.5rem"
                }}
              >
                <strong>
                  {tr.medicine_sku} — {tr.medicine_name}: {tr.quantity_base} units (
                  {tr.from_facility_code}
                  {tr.via_relay_facility_id ? " -> Relay" : ""} &rarr; {tr.to_facility_code})
                </strong>
                <span>
                  Status: <strong>{tr.status}</strong>
                  {tr.is_break_glass ? " [BREAK-GLASS]" : ""}
                </span>
              </div>
              <p style={{ margin: "0.45rem 0" }}>{tr.narrative}</p>
              <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                <button type="button" onClick={() => void handleDownloadPdf(tr.id)}>
                  {t.printPdf}
                </button>
                {tr.status === "DONOR_CONFIRMED" && (
                  <button
                    type="button"
                    className="primary"
                    onClick={async () => {
                      await api.dispatchTransfer(tr.id);
                      announce("Shipment dispatched (TRANSFER_OUT recorded).");
                      await loadAll();
                    }}
                  >
                    {t.dispatch}
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
      </section>

      <section className="card" aria-labelledby="proc-heading">
        <h2 id="proc-heading" style={{ marginTop: 0 }}>
          Transfer-Before-Buy Procurement Recommendations
        </h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Facility</th>
                <th scope="col">Medicine</th>
                <th scope="col">Inbound Offset</th>
                <th scope="col">Order Qty</th>
                <th scope="col">Cost</th>
                <th scope="col">Savings</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {procurement.map((p) => (
                <tr key={p.id}>
                  <td>{p.facility_id.slice(0, 8)}...</td>
                  <td>{p.medicine_id.slice(0, 8)}...</td>
                  <td>{p.inbound_transfer_offset}</td>
                  <td>{p.recommended_qty_base}</td>
                  <td>&#8377;{p.total_cost.toFixed(0)}</td>
                  <td>&#8377;{p.savings_inr.toFixed(0)}</td>
                  <td>{p.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};

export default CommandCenterPage;
