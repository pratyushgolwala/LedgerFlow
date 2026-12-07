import { useEffect } from "react";
import { getInvoiceExportUrl } from "../api.js";
import { formatCurrency, formatNumber } from "../format.js";

const AGING_BUCKETS = [
  { value: "", label: "All aging buckets" },
  { value: "paid", label: "Paid ($0 open)" },
  { value: "current", label: "Current (not due yet)" },
  { value: "0-30", label: "0–30 days overdue" },
  { value: "31-60", label: "31–60 days overdue" },
  { value: "61-90", label: "61–90 days overdue" },
  { value: "90+", label: "90+ days overdue" },
];

export function bucketTone(bucket) {
  if (bucket === "paid") return "ok";
  if (bucket === "current") return "info";
  if (bucket === "0-30" || bucket === "31-60") return "warn";
  return "danger";
}

export default function InvoiceModal({
  isOpen,
  onClose,
  filters,
  onUpdateFilter,
  onResetFilters,
  filterOptions,
  invoicesData,
  loading,
  error,
  offset,
  pageSize,
  onPageChange,
}) {
  useEffect(() => {
    if (!isOpen) return undefined;

    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function handleKeyDown(event) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const customers = filterOptions?.customers || [];
  const brokers = filterOptions?.brokers || [];

  const customerLabel =
    customers.find((c) => c.customer_id === filters.customerId)?.customer_name ||
    filters.customerId;
  const brokerLabel =
    filters.brokerId === "DIRECT"
      ? "Direct House Sales"
      : brokers.find((b) => b.broker_id === filters.brokerId)?.broker_name ||
        filters.brokerId;

  const activePills = [];
  if (filters.agingBucket) {
    activePills.push({
      key: "bucket",
      label: `Bucket: ${filters.agingBucket}`,
      onRemove: () => onUpdateFilter({ agingBucket: "" }),
    });
  }
  if (filters.customerId) {
    activePills.push({
      key: "customer",
      label: `Customer: ${customerLabel}`,
      onRemove: () => onUpdateFilter({ customerId: "" }),
    });
  }
  if (filters.brokerId) {
    activePills.push({
      key: "broker",
      label:
        filters.brokerId === "DIRECT"
          ? "Channel: Direct House Sales"
          : `Broker: ${brokerLabel}`,
      onRemove: () => onUpdateFilter({ brokerId: "" }),
    });
  }
  if (filters.overdueOnly) {
    activePills.push({
      key: "overdue",
      label: "Overdue Only",
      onRemove: () => onUpdateFilter({ overdueOnly: false }),
    });
  }

  const totalCount = invoicesData?.total_count || 0;
  const items = invoicesData?.items || [];
  const startRow = totalCount === 0 ? 0 : offset + 1;
  const endRow = Math.min(offset + items.length, totalCount);

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={onClose}
    >
      <div
        className="modal-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="invoice-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <div>
            <div className="modal-title-row">
              <h2 id="invoice-modal-title">Invoice Drilldown</h2>
              <span className="pill info">
                {formatNumber(totalCount)} matching
              </span>
            </div>
            <p className="muted small">
              Reconciled open balances after settled cash payments and approved credit notes.
            </p>
          </div>
          <button
            type="button"
            className="modal-close-btn"
            aria-label="Close invoice drilldown modal"
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div className="modal-controls">
          <select
            aria-label="Filter by aging bucket"
            className="filter-select"
            value={filters.agingBucket}
            onChange={(e) => onUpdateFilter({ agingBucket: e.target.value })}
          >
            {AGING_BUCKETS.map((opt) => (
              <option key={opt.value || "all"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by customer"
            className="filter-select"
            value={filters.customerId}
            onChange={(e) => onUpdateFilter({ customerId: e.target.value })}
          >
            <option value="">All customers ({customers.length})</option>
            {customers.map((c) => (
              <option key={c.customer_id} value={c.customer_id}>
                {c.customer_name} ({c.customer_id})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by broker or channel"
            className="filter-select"
            value={filters.brokerId}
            onChange={(e) => onUpdateFilter({ brokerId: e.target.value })}
          >
            <option value="">All brokers &amp; direct</option>
            <option value="DIRECT">Direct House Sales (No Broker)</option>
            {brokers.map((b) => (
              <option key={b.broker_id} value={b.broker_id}>
                {b.broker_name} ({b.region})
              </option>
            ))}
          </select>

          <label className="checkbox-toggle">
            <input
              type="checkbox"
              checked={filters.overdueOnly}
              onChange={(e) => onUpdateFilter({ overdueOnly: e.target.checked })}
            />
            <span>Overdue only</span>
          </label>

          <a
            href={getInvoiceExportUrl(filters)}
            download="ledgerflow_invoices.csv"
            className="btn-secondary link-btn modal-export-btn"
          >
            Download CSV
          </a>

          {activePills.length > 0 && (
            <button
              type="button"
              className="btn-secondary"
              onClick={onResetFilters}
            >
              Reset
            </button>
          )}
        </div>

        {activePills.length > 0 && (
          <div className="filter-bar modal-pills-bar">
            <div className="pill-group">
              {activePills.map((pill) => (
                <button
                  key={pill.key}
                  type="button"
                  className="filter-pill"
                  onClick={pill.onRemove}
                >
                  <span>{pill.label}</span>
                  <span aria-hidden="true">×</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {error && <div className="alert error">{error}</div>}

        <div className="modal-body table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Invoice</th>
                <th>Customer</th>
                <th>Broker / Channel</th>
                <th>Due Date</th>
                <th className="num">Invoiced</th>
                <th className="num">Paid</th>
                <th className="num">Credited</th>
                <th className="num">Open</th>
                <th className="num">Overdue</th>
                <th>Bucket</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={10} className="empty-cell">
                    Loading invoices...
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={10} className="empty-cell">
                    No invoices match the current filters.
                  </td>
                </tr>
              ) : (
                items.map((inv) => (
                  <tr key={inv.invoice_id}>
                    <td>
                      <div className="cell-main">{inv.invoice_id}</div>
                      <div className="cell-sub">{inv.sku}</div>
                    </td>
                    <td>{inv.customer_name}</td>
                    <td>{inv.broker_name || <span className="muted">Direct</span>}</td>
                    <td>{inv.due_date}</td>
                    <td className="num">{formatCurrency(inv.invoice_amount)}</td>
                    <td className="num">{formatCurrency(inv.total_paid)}</td>
                    <td className="num">{formatCurrency(inv.total_credited)}</td>
                    <td className="num strong">{formatCurrency(inv.open_balance)}</td>
                    <td className="num">
                      {inv.days_overdue > 0 ? `${inv.days_overdue} days` : "—"}
                    </td>
                    <td>
                      <span className={`pill ${bucketTone(inv.aging_bucket)}`}>
                        {inv.aging_bucket}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="modal-footer pagination-bar">
          <span className="muted small">
            Showing {startRow}–{endRow} of {formatNumber(totalCount)} invoices
          </span>
          <div className="pagination-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={offset === 0 || loading}
              onClick={() => onPageChange(Math.max(0, offset - pageSize))}
            >
              Previous
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={offset + pageSize >= totalCount || loading}
              onClick={() => onPageChange(offset + pageSize)}
            >
              Next
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
