import React, { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  type AuthUser,
  type DashboardSummary,
  type FacilityItem,
  type MedicineItem,
  type ProcurementItem,
  type TransferItem
} from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { FacilityInventoryManager } from "../components/FacilityInventoryManager";
import { Icon } from "../components/Icon";
import { StatCard } from "../components/StatCard";
import { StatusBadge } from "../components/StatusBadge";
import { TransferCard } from "../components/TransferCard";
import { formatInr, formatNumber } from "../lib/format";
import type { Lang, Translations } from "../i18n/translations";

const ForecastChartAndTable = lazy(() => import("../components/ForecastChartAndTable"));

interface Props {
  user: AuthUser;
  lang: Lang;
  t: Translations;
  announce: (msg: string) => void;
}

const FIXTURES = [
  { id: "problem_statement_xyz", label: "Problem statement" },
  { id: "operational_multibatch", label: "Operational multi-batch" }
] as const;

export const CommandCenterPage: React.FC<Props> = ({ user, lang, t, announce }) => {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [transfers, setTransfers] = useState<TransferItem[]>([]);
  const [procurement, setProcurement] = useState<ProcurementItem[]>([]);
  const [facilities, setFacilities] = useState<FacilityItem[]>([]);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [auditResult, setAuditResult] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [procQuery, setProcQuery] = useState("");

  const loadAll = useCallback(async () => {
    const [sum, trs, procs, facs, meds] = await Promise.all([
      api.getDashboard(50),
      api.getTransfers(lang),
      api.getProcurement(),
      api.getFacilities(),
      api.getMedicines()
    ]);
    setSummary(sum);
    setTransfers(trs);
    setProcurement(procs);
    setFacilities(facs);
    setMedicines(meds);
  }, [lang]);

  useEffect(() => {
    let active = true;
    void loadAll().catch(() => {
      if (active) announce("Unable to load the command center right now.");
    });
    return () => {
      active = false;
    };
  }, [loadAll, announce]);

  const facilityById = useMemo(
    () => new Map(facilities.map((facility) => [facility.id, facility])),
    [facilities]
  );
  const medicineById = useMemo(
    () => new Map(medicines.map((medicine) => [medicine.id, medicine])),
    [medicines]
  );

  const filteredProcurement = useMemo(() => {
    const query = procQuery.trim().toLowerCase();
    if (!query) return procurement;
    return procurement.filter((row) => {
      const facility = facilityById.get(row.facility_id);
      const medicine = medicineById.get(row.medicine_id);
      return [facility?.code, facility?.name, medicine?.sku, medicine?.name, row.status]
        .filter(Boolean)
        .some((value) => value!.toLowerCase().includes(query));
    });
  }, [procurement, procQuery, facilityById, medicineById]);

  const totalSavings = useMemo(
    () => filteredProcurement.reduce((sum, row) => sum + row.savings_inr, 0),
    [filteredProcurement]
  );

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

  const kpis = summary?.kpis;

  return (
    <div className="page-stack">
      <section className="scenario-bar" aria-labelledby="fixture-switch-heading">
        <div className="scenario-meta">
          <span className="scenario-icon" aria-hidden="true">
            <Icon name="database" size={19} />
          </span>
          <div>
            <div className="scenario-label" id="fixture-switch-heading">
              {t.fixtureLabel}
            </div>
            <div className="scenario-name">
              {FIXTURES.find((fixture) => fixture.id === summary?.fixture_id)?.label ??
                summary?.fixture_id ??
                "operational_multibatch"}
            </div>
          </div>
        </div>
        <div className="scenario-actions">
          {FIXTURES.map((fixture) => (
            <button
              key={fixture.id}
              type="button"
              disabled={busy}
              aria-pressed={summary?.fixture_id === fixture.id}
              onClick={() => void handleFixtureSwitch(fixture.id)}
            >
              {fixture.label}
            </button>
          ))}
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
            <Icon name="refresh" size={15} />
            {t.recompute}
          </button>
          {(user.role === "AUDITOR" || user.role === "ADMIN") && (
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const res = await api.verifyAudit();
                const msg = res.valid
                  ? `Audit chain verified (${res.entries_verified} entries, Ed25519 OK)`
                  : `Audit tamper alert: ${res.failure_code}`;
                setAuditResult(msg);
                announce(msg);
              }}
            >
              <Icon name="shield" size={15} />
              {t.verifyAudit}
            </button>
          )}
        </div>
      </section>

      {auditResult && (
        <p role="status" className={`alert-inline${auditResult.includes("verified") ? " info" : ""}`}>
          <Icon name={auditResult.includes("verified") ? "check" : "alert"} size={16} />
          {auditResult}
        </p>
      )}

      <FacilityInventoryManager
        user={user}
        facilities={facilities}
        medicines={medicines}
        riskItems={summary?.items ?? []}
        onUpdated={loadAll}
        announce={announce}
      />

      {kpis && (
        <section className="grid-kpis" aria-label="Key supply indicators">
          <StatCard
            label={t.kpiCritical}
            value={formatNumber(kpis.critical_series_count)}
            hint="Series below the safety threshold"
            icon="alert"
            tone="danger"
          />
          <StatCard
            label={t.kpiWastage}
            value={formatInr(kpis.projected_wastage_inr)}
            hint="Projected over the next 14 days"
            icon="clock"
            tone="warning"
          />
          <StatCard
            label={t.kpiPending}
            value={formatNumber(kpis.pending_transfers_count)}
            hint="Awaiting governance approval"
            icon="truck"
            tone="brand"
          />
          <StatCard
            label={t.kpiSavings}
            value={formatInr(kpis.procurement_savings_inr)}
            hint="Avoided purchase spend"
            icon="rupee"
            tone="success"
          />
        </section>
      )}

      {summary && (
        <Suspense
          fallback={
            <div className="card">
              <div className="skeleton" style={{ width: "38%", height: "1.1rem" }} />
              <div className="skeleton" style={{ width: "100%", height: "16rem", marginTop: "1rem" }} />
            </div>
          }
        >
          <ForecastChartAndTable items={summary.items} t={t} />
        </Suspense>
      )}

      <section aria-labelledby="transfer-cards-heading">
        <div className="section-head">
          <div>
            <h2 id="transfer-cards-heading" className="section-title">
              Actionable redistribution
            </h2>
            <p className="section-sub">
              Grounded transfer proposals with route, batch and quantified impact.
            </p>
          </div>
          <span className="badge neutral">{transfers.length} proposals</span>
        </div>
        {transfers.length === 0 ? (
          <div className="card">
            <EmptyState
              icon="truck"
              title="No redistribution proposals"
              text="Run a recompute to evaluate the active fixture."
            />
          </div>
        ) : (
          <div className="transfer-grid">
            {transfers.map((transfer) => (
              <TransferCard
                key={transfer.id}
                transfer={transfer}
                actions={
                  <>
                    <button type="button" onClick={() => void handleDownloadPdf(transfer.id)}>
                      <Icon name="download" size={15} />
                      {t.printPdf}
                    </button>
                    {transfer.status === "DONOR_CONFIRMED" && (
                      <button
                        type="button"
                        className="primary"
                        onClick={async () => {
                          await api.dispatchTransfer(transfer.id);
                          announce("Shipment dispatched (TRANSFER_OUT recorded).");
                          await loadAll();
                        }}
                      >
                        <Icon name="truck" size={15} />
                        {t.dispatch}
                      </button>
                    )}
                  </>
                }
              />
            ))}
          </div>
        )}
      </section>

      <section className="card solid" aria-labelledby="proc-heading">
        <div className="card-header">
          <div>
            <h2 id="proc-heading" className="card-title">
              Transfer-before-buy procurement
            </h2>
            <p className="card-sub">
              Purchase only after surplus stock has been redistributed. Savings shown are
              avoided spend.
            </p>
          </div>
          <div className="toolbar">
            <label className="search-box">
              <Icon name="search" size={15} />
              <span className="sr-only">Search procurement recommendations</span>
              <input
                type="search"
                placeholder="Search facility or medicine"
                value={procQuery}
                onChange={(event) => setProcQuery(event.target.value)}
              />
            </label>
            <span className="badge healthy">
              <span className="badge-dot" aria-hidden="true" />
              {formatInr(totalSavings)} saved
            </span>
          </div>
        </div>

        {filteredProcurement.length === 0 ? (
          <EmptyState
            icon="package"
            title="No matching purchase lines"
            text="Clear the search or switch the active fixture."
          />
        ) : (
          <div
            className="table-scroll"
            role="region"
            aria-label="Procurement recommendations table"
          >
            <table>
              <thead>
                <tr>
                  <th scope="col">Facility</th>
                  <th scope="col">Medicine</th>
                  <th scope="col">Inbound offset</th>
                  <th scope="col">Order qty</th>
                  <th scope="col">Cost</th>
                  <th scope="col">Savings</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {filteredProcurement.map((row) => {
                  const facility = facilityById.get(row.facility_id);
                  const medicine = medicineById.get(row.medicine_id);
                  return (
                    <tr key={row.id}>
                      <td>
                        <strong>{facility?.code ?? `${row.facility_id.slice(0, 8)}…`}</strong>
                        <div className="muted">{facility?.name ?? "Unknown facility"}</div>
                      </td>
                      <td>
                        <strong>{medicine?.sku ?? `${row.medicine_id.slice(0, 8)}…`}</strong>
                        <div className="muted">{medicine?.name ?? "Unknown medicine"}</div>
                      </td>
                      <td className="num">{formatNumber(row.inbound_transfer_offset)}</td>
                      <td className="num">{formatNumber(row.recommended_qty_base)}</td>
                      <td className="num">{formatInr(row.total_cost)}</td>
                      <td className="num">
                        <strong>{formatInr(row.savings_inr)}</strong>
                      </td>
                      <td>
                        <StatusBadge status={row.status} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};

export default CommandCenterPage;
