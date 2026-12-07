import { useEffect, useState } from "react";
import {
  getInvoices,
  getReceivablesFilters,
  getReceivablesRisk,
  getReceivablesSummary,
  getReceivablesTrends,
} from "../api.js";
import { formatCurrency, formatNumber, formatPercent } from "../format.js";
import InfoTooltip from "./InfoTooltip.jsx";
import InvoiceModal, { bucketTone } from "./InvoiceModal.jsx";

const PAGE_SIZE = 15;

const INITIAL_FILTERS = {
  agingBucket: "",
  customerId: "",
  brokerId: "",
  overdueOnly: false,
};

function formatMonthLabel(ym) {
  if (!ym || !ym.includes("-")) return ym || "";
  const [year, month] = ym.split("-");
  const dt = new Date(Number(year), Number(month) - 1, 1);
  if (Number.isNaN(dt.getTime())) return ym;
  return dt.toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

export default function ReceivablesView({ refreshKey = 0 }) {
  const [summary, setSummary] = useState(null);
  const [trends, setTrends] = useState([]);
  const [hoveredMonth, setHoveredMonth] = useState(null);
  const [risk, setRisk] = useState(null);
  const [filterOptions, setFilterOptions] = useState({ customers: [], brokers: [] });
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState("");

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [filters, setFilters] = useState(INITIAL_FILTERS);
  const [offset, setOffset] = useState(0);
  const [invoicesData, setInvoicesData] = useState({ total_count: 0, items: [] });
  const [invoicesLoading, setInvoicesLoading] = useState(false);
  const [invoicesError, setInvoicesError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setOverviewLoading(true);
    setOverviewError("");

    Promise.all([
      getReceivablesSummary(),
      getReceivablesTrends(),
      getReceivablesRisk(10),
      getReceivablesFilters(),
    ])
      .then(([summaryRes, trendsRes, riskRes, filtersRes]) => {
        if (!cancelled) {
          setSummary(summaryRes);
          setTrends(trendsRes?.items || []);
          setRisk(riskRes);
          setFilterOptions(filtersRes);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setOverviewError(err.message || "Failed to load receivables overview.");
        }
      })
      .finally(() => {
        if (!cancelled) setOverviewLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  useEffect(() => {
    if (!isModalOpen) return undefined;

    let cancelled = false;
    setInvoicesLoading(true);
    setInvoicesError("");

    getInvoices({
      agingBucket: filters.agingBucket,
      customerId: filters.customerId,
      brokerId: filters.brokerId,
      overdueOnly: filters.overdueOnly,
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        if (!cancelled) setInvoicesData(res);
      })
      .catch((err) => {
        if (!cancelled) setInvoicesError(err.message || "Failed to load invoices.");
      })
      .finally(() => {
        if (!cancelled) setInvoicesLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isModalOpen, filters, offset, refreshKey]);

  function openModalWithFilters(nextFilters) {
    setFilters({ ...INITIAL_FILTERS, ...nextFilters });
    setOffset(0);
    setIsModalOpen(true);
  }

  function updateModalFilter(patch) {
    setFilters((prev) => ({ ...prev, ...patch }));
    setOffset(0);
  }

  function resetModalFilters() {
    setFilters(INITIAL_FILTERS);
    setOffset(0);
  }

  const maxBucketInvoiced = Math.max(
    1,
    ...(summary?.aging_breakdown || []).map((row) => row.invoiced_amount || 0)
  );

  const maxTrendValue = Math.max(
    1,
    ...trends.flatMap((t) => [t.invoiced_amount || 0, t.collected_amount || 0])
  );

  return (
    <div className="stack">
      <div className="overview-header">
        <p className="view-intro">
          Track open B2B wholesale invoices, past-due receivables, customer credit exposure, and broker risk—click any bucket, customer, or broker to inspect matching invoices.
        </p>
        <button
          type="button"
          className="btn-primary"
          onClick={() => openModalWithFilters({})}
        >
          Browse All Invoices
        </button>
      </div>

      {overviewError && <div className="alert error">{overviewError}</div>}

      {overviewLoading && !summary ? (
        <section className="panel">
          <p className="muted">Loading receivables metrics...</p>
        </section>
      ) : (
        summary && (
          <>
            <section className="kpi-grid">
              <article className="kpi-card">
                <span className="kpi-label">Total Invoiced</span>
                <strong className="kpi-value">{formatCurrency(summary.total_invoiced)}</strong>
                <span className="kpi-meta">{formatNumber(summary.active_invoices)} active invoices</span>
              </article>

              <article className="kpi-card">
                <span className="kpi-label">
                  Collected Cash
                  <InfoTooltip
                    label="Collected Cash and Credited explanation"
                    align="left"
                    text="Cash from settled payments only (failed or pending payments are excluded). Approved credit notes reflect returns or price adjustments that also lower what the customer owes."
                  />
                </span>
                <strong className="kpi-value">{formatCurrency(summary.total_collected)}</strong>
                <span className="kpi-meta">
                  + {formatCurrency(summary.total_credited)} credited
                </span>
              </article>

              <article className="kpi-card">
                <span className="kpi-label">
                  Open Receivables
                  <InfoTooltip
                    label="Open Receivables explanation"
                    align="center"
                    text="Total unpaid balance remaining across active (non-void) invoices after subtracting settled payments and approved credit notes."
                  />
                </span>
                <strong className="kpi-value">{formatCurrency(summary.open_balance)}</strong>
                <span className="kpi-meta">Unsettled working capital</span>
              </article>

              <article className="kpi-card">
                <span className="kpi-label">
                  Overdue Share
                  <InfoTooltip
                    label="Overdue Share explanation"
                    align="right"
                    text="Percentage of Open Receivables whose invoice due date has already passed (unpaid and overdue)."
                  />
                </span>
                <strong className="kpi-value danger-text">
                  {formatPercent(summary.overdue_pct)}
                </strong>
                <span className="kpi-meta">
                  {formatCurrency(summary.overdue_balance)} past due
                </span>
              </article>

              <article className="kpi-card">
                <span className="kpi-label">
                  DSO
                  <InfoTooltip
                    label="Days Sales Outstanding explanation"
                    align="right"
                    text="Days Sales Outstanding: estimated average days to collect payment after issuing an invoice, computed as (Open Receivables ÷ Total Invoiced) × Period Days."
                  />
                </span>
                <strong className="kpi-value">{summary.dso} days</strong>
                <span className="kpi-meta">{summary.period_days}-day window</span>
              </article>
            </section>

            <section className="panel">
              <div className="panel-head">
                <div>
                  <h2 className="heading-with-tip">
                    Monthly Invoiced vs. Collected Cash
                    <InfoTooltip
                      label="Monthly Trend explanation"
                      align="left"
                      text="Compares monthly billed invoice totals (marts.fct_invoices) against settled cash payments received in that month (staging.stg_payments), showing Net-30/60 collection lag."
                    />
                  </h2>
                  <p className="muted">
                    Hover or focus any month to inspect billed vs. settled cash volume.
                  </p>
                </div>
                <div className="trend-legend">
                  <span className="legend-item">
                    <span className="legend-swatch invoiced" />
                    Invoiced
                  </span>
                  <span className="legend-item">
                    <span className="legend-swatch collected" />
                    Collected
                  </span>
                </div>
              </div>

              {trends.length === 0 ? (
                <p className="muted small">No monthly trend data available for this dataset.</p>
              ) : (
                <div className="trend-chart">
                  <div className="trend-bars-row">
                    {trends.map((point, idx) => {
                      const invPct = Math.max(
                        point.invoiced_amount > 0 ? 4 : 0,
                        Math.round((point.invoiced_amount / maxTrendValue) * 100)
                      );
                      const colPct = Math.max(
                        point.collected_amount > 0 ? 4 : 0,
                        Math.round((point.collected_amount / maxTrendValue) * 100)
                      );
                      const isHovered = hoveredMonth === point.month;
                      const alignClass =
                        idx === 0
                          ? "align-left"
                          : idx === trends.length - 1
                            ? "align-right"
                            : "align-center";

                      return (
                        <div
                          key={point.month}
                          tabIndex={0}
                          className={`trend-month-col ${isHovered ? "active" : ""}`}
                          onMouseEnter={() => setHoveredMonth(point.month)}
                          onMouseLeave={() => setHoveredMonth(null)}
                          onFocus={() => setHoveredMonth(point.month)}
                          onBlur={() => setHoveredMonth(null)}
                        >
                          {isHovered && (
                            <div className={`trend-popover ${alignClass}`} role="status">
                              <div className="strong">{formatMonthLabel(point.month)}</div>
                              <div>Invoiced: {formatCurrency(point.invoiced_amount)}</div>
                              <div>Collected: {formatCurrency(point.collected_amount)}</div>
                              <div className="trend-popover-sub">
                                {formatNumber(point.invoice_count)}{" "}
                                {point.invoice_count === 1 ? "invoice" : "invoices"}
                              </div>
                            </div>
                          )}
                          <div className="trend-bar-stage">
                            <div className="trend-bar-pair">
                              <div
                                className="trend-bar invoiced"
                                style={{ height: `${invPct}%` }}
                                aria-label={`${point.month} invoiced ${formatCurrency(point.invoiced_amount)}`}
                              />
                              <div
                                className="trend-bar collected"
                                style={{ height: `${colPct}%` }}
                                aria-label={`${point.month} collected ${formatCurrency(point.collected_amount)}`}
                              />
                            </div>
                          </div>
                          <div className="trend-month-label">{formatMonthLabel(point.month)}</div>
                          <div className="trend-month-sub">
                            {formatNumber(point.invoice_count)}{" "}
                            {point.invoice_count === 1 ? "invoice" : "invoices"}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </section>

            <section className="panel">
              <div className="panel-head">
                <div>
                  <h2 className="heading-with-tip">
                    Aging Breakdown
                    <InfoTooltip
                      label="Aging Buckets explanation"
                      align="left"
                      text="Paid = $0 balance left; Current = unpaid and not yet past due; 0–30, 31–60, 61–90, and 90+ = days past the invoice due date."
                    />
                  </h2>
                  <p className="muted">Click any aging bucket to inspect its invoices.</p>
                </div>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => openModalWithFilters({})}
                >
                  Browse All Invoices
                </button>
              </div>
              <div className="aging-list">
                {summary.aging_breakdown.map((row) => {
                  const isSelected = isModalOpen && filters.agingBucket === row.aging_bucket;
                  const widthPct = Math.max(
                    4,
                    Math.round((row.invoiced_amount / maxBucketInvoiced) * 100)
                  );
                  return (
                    <button
                      key={row.aging_bucket}
                      type="button"
                      className={`aging-row ${isSelected ? "selected" : ""}`}
                      onClick={() => openModalWithFilters({ agingBucket: row.aging_bucket })}
                    >
                      <div className="aging-label-col">
                        <span className={`pill ${bucketTone(row.aging_bucket)}`}>
                          {row.aging_bucket}
                        </span>
                        <span className="muted small">
                          {row.invoice_count} {row.invoice_count === 1 ? "invoice" : "invoices"}
                        </span>
                      </div>
                      <div className="aging-bar-track">
                        <div
                          className={`aging-bar-fill ${bucketTone(row.aging_bucket)}`}
                          style={{ width: `${widthPct}%` }}
                        />
                      </div>
                      <div className="aging-values">
                        <strong>{formatCurrency(row.open_balance)} open</strong>
                        <span className="muted small">
                          of {formatCurrency(row.invoiced_amount)}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>
          </>
        )
      )}

      {risk && (
        <section className="two-col-grid risk-panels-grid">
          <article className="panel risk-panel">
            <div className="panel-head">
              <div>
                <h2>Top Risky Customers</h2>
                <p className="muted">
                  Sorted by overdue balance. Click any customer to open their invoices.
                </p>
              </div>
            </div>
            <div className="table-wrap risk-table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Customer</th>
                    <th>
                      <span className="th-inline">
                        Risk Tier
                        <InfoTooltip
                          label="Risk Tier explanation"
                          align="left"
                          text="Credit risk rating (low, medium, high) assigned to the buyer account and tracked historically via dbt SCD Type 2 snapshots."
                        />
                      </span>
                    </th>
                    <th className="num">Open / Limit</th>
                    <th className="num">
                      <span className="th-inline">
                        Credit Util %
                        <InfoTooltip
                          label="Credit Utilization percentage explanation"
                          align="right"
                          text="(Customer Open Balance ÷ Credit Limit) × 100. Values near or above 100% indicate accounts exceeding their approved credit limit."
                        />
                      </span>
                    </th>
                    <th className="num">Overdue</th>
                  </tr>
                </thead>
                <tbody>
                  {risk.customers.map((cust) => {
                    const isSelected = isModalOpen && filters.customerId === cust.customer_id;
                    return (
                      <tr
                        key={cust.customer_id}
                        className={`clickable-row ${isSelected ? "selected" : ""}`}
                        onClick={() => openModalWithFilters({ customerId: cust.customer_id })}
                      >
                        <td>
                          <div className="cell-main">{cust.customer_name}</div>
                          <div className="cell-sub">
                            {cust.customer_id} · {cust.city || "No city"}
                          </div>
                        </td>
                        <td>
                          <span
                            className={`pill ${
                              cust.risk_tier === "high"
                                ? "danger"
                                : cust.risk_tier === "medium"
                                  ? "warn"
                                  : "ok"
                            }`}
                          >
                            {cust.risk_tier}
                          </span>
                        </td>
                        <td className="num">
                          <div className="nowrap">{formatCurrency(cust.open_balance)}</div>
                          <div className="cell-sub nowrap">/ {formatCurrency(cust.credit_limit)}</div>
                        </td>
                        <td className="num">{formatPercent(cust.credit_utilization_pct)}</td>
                        <td className="num strong danger-text">
                          {formatCurrency(cust.overdue_balance)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </article>

          <article className="panel risk-panel">
            <div className="panel-head">
              <div>
                <h2 className="heading-with-tip">
                  Broker Risk &amp; Direct Sales
                  <InfoTooltip
                    label="Broker Commission and Direct Channel explanation"
                    align="right"
                    text="Shows overdue exposure by commissioned sales broker (Commission % is tracked via SCD Type 2) separately from Direct House Sales that have no broker assigned."
                  />
                </h2>
                <p className="muted">
                  Click the direct channel card or any broker row to inspect invoices.
                </p>
              </div>
            </div>

            {risk.direct_sales && (
              <div
                role="button"
                tabIndex={0}
                className={`direct-card ${
                  isModalOpen && filters.brokerId === "DIRECT" ? "selected" : ""
                }`}
                onClick={() => openModalWithFilters({ brokerId: "DIRECT" })}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openModalWithFilters({ brokerId: "DIRECT" });
                  }
                }}
              >
                <div>
                  <div className="direct-title-row">
                    <span className="pill info">Direct Channel (No Broker)</span>
                    <InfoTooltip
                      label="Direct Channel explanation"
                      align="left"
                      text="In-house wholesale orders with no external sales broker assigned (broker_id is NULL), separated so broker rankings stay accurate."
                    />
                  </div>
                  <div className="cell-sub">
                    {risk.direct_sales.invoice_count} invoices ·{" "}
                    {formatCurrency(risk.direct_sales.open_balance)} open
                  </div>
                </div>
                <div className="direct-metrics">
                  <strong className="danger-text">
                    {formatCurrency(risk.direct_sales.overdue_balance)} overdue
                  </strong>
                  <span className="cell-sub">
                    {formatPercent(risk.direct_sales.overdue_pct)} of open
                  </span>
                </div>
              </div>
            )}

            <div className="table-wrap risk-table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>
                      <span className="th-inline">
                        Broker
                        <InfoTooltip
                          label="Broker Commission percentage explanation"
                          align="left"
                          text="Sales agent and their commission percentage rate on wholesale orders (updated over time in SCD Type 2 snapshots)."
                        />
                      </span>
                    </th>
                    <th>Region</th>
                    <th className="num">Open</th>
                    <th className="num">Overdue %</th>
                    <th className="num">Overdue</th>
                  </tr>
                </thead>
                <tbody>
                  {risk.brokers.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="empty-cell">
                        No named brokers in the active dataset.
                      </td>
                    </tr>
                  ) : (
                    risk.brokers.map((broker) => {
                      const isSelected = isModalOpen && filters.brokerId === broker.broker_id;
                      return (
                        <tr
                          key={broker.broker_id}
                          className={`clickable-row ${isSelected ? "selected" : ""}`}
                          onClick={() => openModalWithFilters({ brokerId: broker.broker_id })}
                        >
                          <td>
                            <div className="cell-main">{broker.broker_name}</div>
                            <div className="cell-sub">
                              {broker.broker_id} · {(broker.commission_rate * 100).toFixed(2)}% commission
                            </div>
                          </td>
                          <td>{broker.region}</td>
                          <td className="num">{formatCurrency(broker.open_balance)}</td>
                          <td className="num">{formatPercent(broker.overdue_pct)}</td>
                          <td className="num strong danger-text">
                            {formatCurrency(broker.overdue_balance)}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </article>
        </section>
      )}

      <InvoiceModal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        filters={filters}
        onUpdateFilter={updateModalFilter}
        onResetFilters={resetModalFilters}
        filterOptions={filterOptions}
        invoicesData={invoicesData}
        loading={invoicesLoading}
        error={invoicesError}
        offset={offset}
        pageSize={PAGE_SIZE}
        onPageChange={setOffset}
      />
    </div>
  );
}
