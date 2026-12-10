import React, { useEffect, useRef, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ErrorBar,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis
} from "recharts";
import type { RiskSummaryItem } from "../api/client";
import { formatDecimal, formatNumber, formatPercent } from "../lib/format";
import type { Translations } from "../i18n/translations";
import { EmptyState } from "./EmptyState";
import { Icon } from "./Icon";
import { RiskBadge } from "./RiskBadge";

interface Props {
  items: RiskSummaryItem[];
  t: Translations;
}

const riskColor = (level: RiskSummaryItem["risk_level"]): string => {
  if (level === "CRITICAL") return "var(--crit-fg)";
  if (level === "WARNING") return "var(--warn-fg)";
  return "var(--ok-fg)";
};

/**
 * Chart <-> Data Table parity component (WCAG 1.1.1, 1.4.13, 2.1.1).
 */
export const ForecastChartAndTable: React.FC<Props> = ({ items, t }) => {
  const [showTable, setShowTable] = useState(false);
  const [query, setQuery] = useState("");
  const [risk, setRisk] = useState<"ALL" | RiskSummaryItem["risk_level"]>("ALL");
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

  const filtered = items.filter((row) => {
    const matchesRisk = risk === "ALL" || row.risk_level === risk;
    const needle = query.trim().toLowerCase();
    const matchesQuery =
      needle.length === 0 ||
      [row.facility_code, row.facility_name, row.medicine_sku, row.medicine_name]
        .join(" ")
        .toLowerCase()
        .includes(needle);
    return matchesRisk && matchesQuery;
  });

  const chartData = filtered.slice(0, 8).map((row) => ({
    label: `${row.facility_code} · ${row.medicine_sku}`,
    p10: row.dos_p10,
    p50: row.dos_p50,
    p90: row.dos_p90,
    range: [Math.max(0, row.dos_p50 - row.dos_p10), Math.max(0, row.dos_p90 - row.dos_p50)],
    risk: row.risk_level
  }));

  return (
    <section className="card" aria-labelledby="risk-viz-heading">
      <div className="card-header">
        <div>
          <h2 id="risk-viz-heading" className="card-title">
            Days of supply &amp; stockout risk
          </h2>
          <p className="card-sub">
            P50 bars with P10–P90 uncertainty range · {filtered.length} of {items.length} series
          </p>
        </div>
        <div className="toolbar">
          <label className="search-box">
            <Icon name="search" size={15} />
            <span className="sr-only">Search facility or medicine</span>
            <input
              type="search"
              placeholder="Search facility or medicine"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <select
            aria-label="Filter by risk level"
            value={risk}
            onChange={(event) => setRisk(event.target.value as typeof risk)}
          >
            <option value="ALL">All risk levels</option>
            <option value="CRITICAL">Critical only</option>
            <option value="WARNING">Warning only</option>
            <option value="HEALTHY">Healthy only</option>
          </select>
          <button
            type="button"
            onClick={() => setShowTable((prev) => !prev)}
            aria-pressed={showTable}
          >
            <Icon name={showTable ? "command" : "file"} size={15} />
            {showTable ? t.viewAsChart : t.viewAsTable}
          </button>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon="search"
          title="No series match these filters"
          text="Try a different facility, medicine or risk level."
        />
      ) : !showTable ? (
        <>
          <div className="chart-wrap" ref={chartContainerRef}>
            <div
              role="region"
              aria-label="Days of supply P50 bar chart with P10 to P90 range"
              style={{ width: "100%", height: "100%" }}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 12, right: 18, left: 0, bottom: 34 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" vertical={false} />
                  <XAxis
                    dataKey="label"
                    stroke="var(--text-tertiary)"
                    tick={{ fontSize: 10.5, fill: "var(--text-secondary)" }}
                    interval="preserveStartEnd"
                    minTickGap={10}
                    padding={{ left: 18, right: 12 }}
                    angle={-16}
                    textAnchor="end"
                    height={54}
                  />
                  <YAxis
                    stroke="var(--text-tertiary)"
                    tick={{ fontSize: 10.5, fill: "var(--text-secondary)" }}
                    tickFormatter={(value: number) => `${value}d`}
                    width={44}
                  />
                  <Tooltip
                    cursor={{ fill: "var(--bg-muted)" }}
                    contentStyle={{
                      backgroundColor: "var(--bg-surface)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-strong)",
                      borderRadius: 10,
                      boxShadow: "var(--shadow-card)",
                      fontSize: 12
                    }}
                    labelStyle={{ color: "var(--text-primary)", fontWeight: 700 }}
                    formatter={(value, name) => [
                      `${formatDecimal(Number(value))} days`,
                      name === "p50" ? "DOS P50" : String(name)
                    ]}
                  />
                  <ReferenceLine
                    y={7}
                    stroke="var(--text-tertiary)"
                    strokeDasharray="5 4"
                    label={{
                      value: "7-day safety",
                      position: "insideTopLeft",
                      fill: "var(--text-tertiary)",
                      fontSize: 10.5
                    }}
                  />
                  <Bar dataKey="p50" name="p50" radius={[6, 6, 0, 0]} maxBarSize={44}>
                    <ErrorBar
                      dataKey="range"
                      width={7}
                      stroke="var(--text-secondary)"
                      strokeWidth={1.4}
                      direction="y"
                    />
                    {chartData.map((row, index) => (
                      <Cell key={`${row.label}-${index}`} fill={riskColor(row.risk)} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <div className="chart-legend" aria-hidden="true" style={{ marginTop: "0.6rem" }}>
            <span className="legend-item">
              <span className="legend-swatch critical" /> Critical
            </span>
            <span className="legend-item">
              <span className="legend-swatch warning" /> Warning
            </span>
            <span className="legend-item">
              <span className="legend-swatch healthy" /> Healthy
            </span>
            <span className="legend-item">
              <span className="legend-swatch range" /> P10–P90 range
            </span>
            <span className="legend-item">
              <span className="legend-swatch threshold" /> 7-day safety line
            </span>
          </div>
        </>
      ) : (
        <div
          className="table-scroll"
          role="region"
          aria-label="Stockout risk data table"
        >
          <table>
            <caption>Facility medicine stockout and wastage risk</caption>
            <thead>
              <tr>
                <th scope="col">Facility</th>
                <th scope="col">Medicine</th>
                <th scope="col">VEN</th>
                <th scope="col">On hand</th>
                <th scope="col">DOS [P10–P90]</th>
                <th scope="col">P(stockout)</th>
                <th scope="col">Risk</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((row) => (
                <tr key={`${row.facility_id}-${row.medicine_id}`}>
                  <td>
                    <strong>{row.facility_code}</strong>
                    <div className="muted">{row.facility_name}</div>
                  </td>
                  <td>
                    <strong>{row.medicine_sku}</strong>
                    <div className="muted">{row.medicine_name}</div>
                  </td>
                  <td>{row.ven_class}</td>
                  <td className="num">{formatNumber(row.on_hand_base)}</td>
                  <td className="num">
                    {formatDecimal(row.dos_p50)}d [{formatDecimal(row.dos_p10)}–
                    {formatDecimal(row.dos_p90)}d]
                  </td>
                  <td className="num">{formatPercent(row.stockout_probability)}</td>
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
