import React, { useEffect, useRef, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis
} from "recharts";
import type { RiskSummaryItem } from "../api/client";
import type { Translations } from "../i18n/translations";
import { RiskBadge } from "./RiskBadge";

interface Props {
  items: RiskSummaryItem[];
  t: Translations;
}

/**
 * Chart <-> Data Table parity component (WCAG 1.1.1, 1.4.13, 2.1.1).
 */
export const ForecastChartAndTable: React.FC<Props> = ({ items, t }) => {
  const [showTable, setShowTable] = useState(false);
  const chartContainerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (
        e.key === "Escape" &&
        chartContainerRef.current &&
        chartContainerRef.current.contains(document.activeElement)
      ) {
        (document.activeElement as HTMLElement).blur();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const chartData = items.slice(0, 12).map((row) => ({
    label: `${row.facility_code} ${row.medicine_sku}`,
    dos_p50: row.dos_p50,
    dos_p10: row.dos_p10,
    dos_p90: row.dos_p90
  }));

  return (
    <section className="card" aria-labelledby="risk-viz-heading">
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.5rem",
          marginBottom: "0.75rem"
        }}
      >
        <h2 id="risk-viz-heading" style={{ margin: 0, fontSize: "1.1rem" }}>
          Days of Supply (P10-P90) &amp; Stockout Risk Queue
        </h2>
        <button
          type="button"
          onClick={() => setShowTable((prev) => !prev)}
          aria-pressed={showTable}
        >
          {showTable ? t.viewAsChart : t.viewAsTable}
        </button>
      </div>

      {!showTable ? (
        <div
          ref={chartContainerRef}
          style={{ width: "100%", height: 280 }}
          role="region"
          aria-label="Days of Supply P50 Bar Chart"
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ top: 10, right: 16, left: 0, bottom: 28 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
              <XAxis
                dataKey="label"
                stroke="var(--text-secondary)"
                tick={{ fontSize: 11 }}
                interval={0}
                angle={-15}
                textAnchor="end"
              />
              <YAxis stroke="var(--text-secondary)" unit="d" />
              <Tooltip
                contentStyle={{
                  backgroundColor: "var(--bg-page)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)"
                }}
              />
              <Bar dataKey="dos_p50" name="DOS P50 (days)" fill="var(--focus-ring)" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <div className="table-scroll">
          <table>
            <caption className="sr-only">Facility medicine stockout and wastage risk</caption>
            <thead>
              <tr>
                <th scope="col">Facility</th>
                <th scope="col">Medicine</th>
                <th scope="col">VEN</th>
                <th scope="col">On Hand</th>
                <th scope="col">DOS [P10-P90]</th>
                <th scope="col">P(Stockout)</th>
                <th scope="col">Risk</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={`${row.facility_id}-${row.medicine_id}`}>
                  <td>
                    {row.facility_code} ({row.facility_name})
                  </td>
                  <td>
                    {row.medicine_sku} — {row.medicine_name}
                  </td>
                  <td>{row.ven_class}</td>
                  <td>{row.on_hand_base}</td>
                  <td>
                    {row.dos_p50.toFixed(1)}d [{row.dos_p10.toFixed(1)}-{row.dos_p90.toFixed(1)}d]
                  </td>
                  <td>{Math.round(row.stockout_probability * 100)}%</td>
                  <td>
                    <RiskBadge level={row.risk_level} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};

export default ForecastChartAndTable;
