const API_BASE = import.meta.env.VITE_API_BASE || "";

function formatApiError(status, bodyText) {
  try {
    const parsed = JSON.parse(bodyText);
    if (parsed && parsed.detail !== undefined) {
      if (typeof parsed.detail === "string") {
        return parsed.detail;
      }
      if (Array.isArray(parsed.detail)) {
        return parsed.detail
          .map((item) => {
            const loc = Array.isArray(item.loc) ? item.loc.join(".") : "";
            return loc ? `${loc}: ${item.msg}` : item.msg || JSON.stringify(item);
          })
          .join("; ");
      }
      return JSON.stringify(parsed.detail);
    }
  } catch {
    // Plain text fallback below
  }
  return bodyText || `HTTP ${status}`;
}

async function requestJson(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options);
  if (!response.ok) {
    const bodyText = await response.text().catch(() => response.statusText);
    throw new Error(formatApiError(response.status, bodyText));
  }
  return response.json();
}

function buildInvoiceQuery({
  agingBucket = "",
  customerId = "",
  brokerId = "",
  overdueOnly = false,
  limit,
  offset,
} = {}) {
  const params = new URLSearchParams();
  if (agingBucket) params.set("aging_bucket", agingBucket);
  if (customerId) params.set("customer_id", customerId);
  if (brokerId) params.set("broker_id", brokerId);
  if (overdueOnly) params.set("overdue_only", "true");
  if (limit !== undefined) params.set("limit", String(limit));
  if (offset !== undefined) params.set("offset", String(offset));
  return params.toString();
}

export function getHealth() {
  return requestJson("/api/health");
}

export function getReceivablesSummary() {
  return requestJson("/api/receivables/summary");
}

export function getReceivablesTrends() {
  return requestJson("/api/receivables/trends");
}

export function getReceivablesRisk(limit = 10) {
  return requestJson(`/api/receivables/risk?limit=${encodeURIComponent(limit)}`);
}

export function getReceivablesFilters() {
  return requestJson("/api/receivables/filters");
}

export function getInvoices({
  agingBucket = "",
  customerId = "",
  brokerId = "",
  overdueOnly = false,
  limit = 25,
  offset = 0,
} = {}) {
  const qs = buildInvoiceQuery({
    agingBucket,
    customerId,
    brokerId,
    overdueOnly,
    limit,
    offset,
  });
  return requestJson(`/api/invoices?${qs}`);
}

export function getInvoiceExportUrl(filters = {}) {
  const qs = buildInvoiceQuery(filters);
  return `${API_BASE}/api/invoices/export${qs ? `?${qs}` : ""}`;
}

export function getPipelineHealth() {
  return requestJson("/api/pipeline/health");
}

export function getScd2Changes() {
  return requestJson("/api/pipeline/scd2-changes");
}

export function getUploadTemplateUrl(format = "xlsx") {
  return `${API_BASE}/api/upload/template?format=${encodeURIComponent(format)}`;
}

export function inspectUpload(files) {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  return requestJson("/api/upload/inspect", {
    method: "POST",
    body: formData,
  });
}

export function runUploadedPipeline(payload) {
  return requestJson("/api/upload/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function resetDemoDataset() {
  return requestJson("/api/pipeline/reset", {
    method: "POST",
  });
}
