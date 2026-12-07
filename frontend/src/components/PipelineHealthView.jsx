import { useEffect, useState } from "react";
import { getPipelineHealth, getScd2Changes } from "../api.js";
import { formatNumber, formatTimestamp } from "../format.js";
import InfoTooltip from "./InfoTooltip.jsx";

const PIPELINE_STAGES = [
  { step: "1", title: "Raw Landing", detail: "raw.* (TEXT + JSONB)" },
  { step: "2", title: "Staging Views", detail: "staging.* (trim & dedupe)" },
  { step: "3", title: "SCD2 Snapshots", detail: "snapshots.* (history)" },
  { step: "4", title: "Marts Star Schema", detail: "marts.* (dims & facts)" },
];

const DBT_CATEGORIES = [
  { id: "uniqueness", label: "Uniqueness & Nulls" },
  { id: "relationships", label: "Foreign Keys" },
  { id: "accepted", label: "Accepted Values" },
  { id: "accounting", label: "Accounting Rules" },
];

function classifyDbtTest(name) {
  const n = String(name || "").toLowerCase();
  if (n.startsWith("unique_") || n.startsWith("not_null_")) return "uniqueness";
  if (n.startsWith("relationships_")) return "relationships";
  if (n.startsWith("accepted_values_")) return "accepted";
  if (n.startsWith("assert_")) return "accounting";
  return "other";
}

function statusTone(status) {
  const s = String(status || "").toLowerCase();
  if (s === "success" || s === "pass") return "ok";
  if (s === "warn" || s === "skipped") return "warn";
  return "danger";
}

export default function PipelineHealthView({ refreshKey = 0, onRefreshParent }) {
  const [data, setData] = useState(null);
  const [scdChanges, setScdChanges] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [dbtFilter, setDbtFilter] = useState("all");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [searchTerm, setSearchTerm] = useState("");

  function loadHealth(notifyParent = false) {
    setLoading(true);
    setError("");
    Promise.all([getPipelineHealth(), getScd2Changes()])
      .then(([healthRes, scdRes]) => {
        setData(healthRes);
        setScdChanges(scdRes?.items || []);
        if (notifyParent && onRefreshParent) onRefreshParent();
      })
      .catch((err) => setError(err.message || "Failed to load pipeline health."))
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    loadHealth(false);
  }, [refreshKey]);

  if (loading && !data) {
    return (
      <section className="panel">
        <p className="muted">Loading pipeline health...</p>
      </section>
    );
  }

  if (error && !data) {
    return <div className="alert error">{error}</div>;
  }

  const batches = data?.batches || [];
  const tableRuns = data?.table_runs || [];
  const dbt = data?.dbt || { available: false, results: [] };
  const latestBatch = batches[0];

  const categoryCounts = DBT_CATEGORIES.map((cat) => {
    const matching = (dbt.results || []).filter(
      (item) => classifyDbtTest(item.name) === cat.id
    );
    const passed = matching.filter((item) => {
      const s = item.status.toLowerCase();
      return s === "pass" || s === "success";
    }).length;
    return { ...cat, total: matching.length, passed };
  });

  const filteredResults = (dbt.results || []).filter((item) => {
    const status = item.status.toLowerCase();
    if (dbtFilter === "passed" && status !== "pass" && status !== "success") return false;
    if (dbtFilter === "issues" && (status === "pass" || status === "success")) return false;
    if (categoryFilter !== "all" && classifyDbtTest(item.name) !== categoryFilter) {
      return false;
    }
    if (
      searchTerm.trim() &&
      !item.name.toLowerCase().includes(searchTerm.trim().toLowerCase())
    ) {
      return false;
    }
    return true;
  });

  return (
    <div className="stack">
      <div className="overview-header">
        <p className="view-intro">
          Monitor raw ERP file ingestion batches, SCD Type 2 snapshot transitions, and automated dbt data-quality tests powering the warehouse.
        </p>
        <button
          type="button"
          className="btn-secondary"
          onClick={() => loadHealth(true)}
          disabled={loading}
        >
          {loading ? "Refreshing..." : "Refresh Health"}
        </button>
      </div>

      {error && <div className="alert error">{error}</div>}

      <section className="pipeline-flow-strip" aria-label="ELT pipeline architecture stages">
        {PIPELINE_STAGES.map((stage, idx) => (
          <div key={stage.step} className="flow-step-group">
            <div className="flow-stage">
              <span className="flow-step-num">{stage.step}</span>
              <div>
                <div className="cell-main">{stage.title}</div>
                <div className="cell-sub">{stage.detail}</div>
              </div>
            </div>
            {idx < PIPELINE_STAGES.length - 1 && (
              <span className="flow-arrow" aria-hidden="true">
                →
              </span>
            )}
          </div>
        ))}
      </section>

      <section className="kpi-grid">
        <article className="kpi-card">
          <span className="kpi-label">
            Latest Ingestion Batch
            <InfoTooltip
              label="Ingestion Batches explanation"
              align="left"
              text="Each dated drop of CSV/JSON ERP files loaded idempotently into PostgreSQL raw.* tables and logged in raw.ingestion_batches."
            />
          </span>
          <strong className="kpi-value">{latestBatch?.batch_id || "—"}</strong>
          <span className="kpi-meta">
            {latestBatch ? formatTimestamp(latestBatch.last_loaded_at) : "No batches"}
          </span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">Batches Recorded</span>
          <strong className="kpi-value">{formatNumber(batches.length)}</strong>
          <span className="kpi-meta">{formatNumber(tableRuns.length)} table loads logged</span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">Latest Batch Rows</span>
          <strong className="kpi-value">
            {latestBatch ? formatNumber(latestBatch.total_rows) : "0"}
          </strong>
          <span className="kpi-meta">
            {latestBatch ? `${latestBatch.tables_count} raw tables` : "—"}
          </span>
        </article>
        <article className="kpi-card">
          <span className="kpi-label">
            dbt Status ({dbt.dbt_command || "n/a"})
            <InfoTooltip
              label="dbt Tests explanation"
              align="right"
              text="Automated SQL checks verifying unique IDs, non-null keys, foreign-key relationships, accepted values, and accounting invariants (payments + credits <= invoice amount)."
            />
          </span>
          <strong className={`kpi-value ${dbt.failed > 0 ? "danger-text" : ""}`}>
            {dbt.available ? `${dbt.passed} / ${dbt.total} passed` : "Unavailable"}
          </strong>
          <span className="kpi-meta">
            {dbt.available ? formatTimestamp(dbt.generated_at) : "run_results.json not found"}
          </span>
        </article>
      </section>

      <section className="two-col-grid">
        <article className="panel">
          <div className="panel-head">
            <div>
              <h2 className="heading-with-tip">
                Ingestion Batch Summary
                <InfoTooltip
                  label="Ingestion Batch Summary explanation"
                  align="left"
                  text="Aggregated status and total rows per batch_id across all 6 raw landing tables."
                />
              </h2>
              <p className="muted">Grouped from raw.ingestion_batches.</p>
            </div>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Batch ID</th>
                  <th className="num">Tables</th>
                  <th className="num">Total Rows</th>
                  <th>Status</th>
                  <th>Loaded At</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((batch) => (
                  <tr key={batch.batch_id}>
                    <td className="strong">{batch.batch_id}</td>
                    <td className="num">{batch.tables_count}</td>
                    <td className="num">{formatNumber(batch.total_rows)}</td>
                    <td>
                      <span className={`pill ${statusTone(batch.status)}`}>{batch.status}</span>
                    </td>
                    <td>{formatTimestamp(batch.last_loaded_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </article>

        <article className="panel">
          <div className="panel-head">
            <div>
              <h2>Per-Table Audit Log</h2>
              <p className="muted">Row counts and status per ingested table.</p>
            </div>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Batch</th>
                  <th>Table</th>
                  <th className="num">Rows</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {tableRuns.map((run) => (
                  <tr key={`${run.batch_id}-${run.table_name}`}>
                    <td>{run.batch_id}</td>
                    <td>raw.{run.table_name}</td>
                    <td className="num">{formatNumber(run.row_count)}</td>
                    <td>
                      <span className={`pill ${statusTone(run.status)}`}>{run.status}</span>
                      {run.error_message && <div className="cell-sub">{run.error_message}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </article>
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2 className="heading-with-tip">
              SCD Type 2 Change Log
              <InfoTooltip
                label="SCD Type 2 Change Log explanation"
                align="left"
                text="Derived via SQL LAG() over snapshots.snap_customers and snapshots.snap_brokers to show exact credit limit, risk tier, terms, and commission updates across batches."
              />
            </h2>
            <p className="muted">
              Historical master-data attribute changes captured across snapshot runs.
            </p>
          </div>
          <span className="pill info">{formatNumber(scdChanges.length)} transitions</span>
        </div>

        {scdChanges.length === 0 ? (
          <p className="muted small">
            No SCD Type 2 attribute transitions recorded yet. Single-batch custom uploads capture baseline snapshots cleanly—switch back to Demo Dataset or run a second batch with modified credit limits or commission rates to inspect historical diffs.
          </p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Entity</th>
                  <th>Attribute</th>
                  <th>Transition (Old → New)</th>
                  <th>Effective From</th>
                </tr>
              </thead>
              <tbody>
                {scdChanges.map((item, idx) => (
                  <tr key={`${item.entity_id}-${item.field_changed}-${idx}`}>
                    <td>
                      <div className="cell-main">
                        <span className={`pill ${item.entity_type === "customer" ? "info" : "warn"}`}>
                          {item.entity_type}
                        </span>{" "}
                        {item.entity_name}
                      </div>
                      <div className="cell-sub">{item.entity_id}</div>
                    </td>
                    <td className="mono">{item.field_changed}</td>
                    <td>
                      <span className="scd-diff">
                        <span className="scd-old">{item.old_value ?? "—"}</span>
                        <span aria-hidden="true">→</span>
                        <span className="scd-new">{item.new_value ?? "—"}</span>
                      </span>
                    </td>
                    <td>{formatTimestamp(item.effective_from)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2 className="heading-with-tip">
              dbt Run &amp; Test Results
              <InfoTooltip
                label="dbt Run and Test Results explanation"
                align="left"
                text="Parsed from dbt target/run_results.json so you can verify every staging, mart, and accounting-invariant test directly in the UI."
              />
            </h2>
            <p className="muted">
              {dbt.available
                ? `Last command: dbt ${dbt.dbt_command || "run"} · ${dbt.passed} passed, ${dbt.failed} failed, ${dbt.warned} warned`
                : "dbt target/run_results.json is unavailable — run dbt test to populate test diagnostics."}
            </p>
          </div>
          {dbt.available && (
            <div className="dbt-controls">
              <input
                type="search"
                className="search-input"
                placeholder="Search test or model..."
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
              />
              <div className="pill-group">
                {[
                  { id: "all", label: `All (${dbt.total})` },
                  { id: "passed", label: `Passed (${dbt.passed})` },
                  { id: "issues", label: `Issues (${dbt.failed + dbt.warned})` },
                ].map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={`tab-btn ${dbtFilter === opt.id ? "active" : ""}`}
                    onClick={() => setDbtFilter(opt.id)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {dbt.available && (
          <>
            <div className="category-chip-row">
              {categoryCounts.map((cat) => {
                const isSelected = categoryFilter === cat.id;
                const allOk = cat.total > 0 && cat.passed === cat.total;
                return (
                  <button
                    key={cat.id}
                    type="button"
                    className={`category-chip ${isSelected ? "selected" : ""}`}
                    onClick={() =>
                      setCategoryFilter(isSelected ? "all" : cat.id)
                    }
                  >
                    <span>{cat.label}</span>
                    <span className={`pill ${allOk ? "ok" : "warn"}`}>
                      {cat.passed}/{cat.total} {allOk ? "✓" : ""}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Resource</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th className="num">Duration</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredResults.length === 0 ? (
                    <tr>
                      <td colSpan={4} className="empty-cell">
                        No dbt results match the filter.
                      </td>
                    </tr>
                  ) : (
                    filteredResults.map((item) => (
                      <tr key={item.unique_id}>
                        <td className="mono">{item.name}</td>
                        <td>{item.resource_type}</td>
                        <td>
                          <span className={`pill ${statusTone(item.status)}`}>{item.status}</span>
                        </td>
                        <td className="num">{item.execution_time.toFixed(3)}s</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
