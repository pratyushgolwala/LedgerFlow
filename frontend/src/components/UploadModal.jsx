import { useEffect, useRef, useState } from "react";
import {
  getUploadTemplateUrl,
  inspectUpload,
  runUploadedPipeline,
} from "../api.js";
import { formatNumber } from "../format.js";

const ACCEPTED_EXTENSIONS = ".xlsx,.dbf,.zip,.xml,.csv,.json";

const ENTITY_LABELS = {
  ignore: "Ignore (do not load)",
  invoices: "Invoices (required)",
  customers: "Customers",
  brokers: "Brokers / Agents",
  products: "Products / SKUs",
  payments: "Payments / Receipts",
  credit_notes: "Credit Notes / Returns",
};

export default function UploadModal({ isOpen, onClose, onPipelineSuccess }) {
  const fileInputRef = useRef(null);
  const [step, setStep] = useState(1);
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [dragActive, setDragActive] = useState(false);

  const [inspecting, setInspecting] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");

  const [uploadSession, setUploadSession] = useState(null);
  const [tableConfigs, setTableConfigs] = useState([]);
  const [asOfDate, setAsOfDate] = useState("");
  const [runResult, setRunResult] = useState(null);

  useEffect(() => {
    if (!isOpen) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function onKeyDown(e) {
      if (e.key === "Escape" && !running && !inspecting) {
        onClose();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [isOpen, onClose, running, inspecting]);

  function resetWizard() {
    setStep(1);
    setSelectedFiles([]);
    setUploadSession(null);
    setTableConfigs([]);
    setAsOfDate("");
    setRunResult(null);
    setError("");
  }

  function handleClose() {
    if (running || inspecting) return;
    resetWizard();
    onClose();
  }

  if (!isOpen) return null;

  function addFiles(fileList) {
    const incoming = Array.from(fileList || []);
    if (!incoming.length) return;
    setError("");
    setSelectedFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}`));
      const merged = [...prev];
      for (const file of incoming) {
        const key = `${file.name}:${file.size}`;
        if (!seen.has(key)) {
          seen.add(key);
          merged.push(file);
        }
      }
      return merged;
    });
  }

  function removeFile(idx) {
    setSelectedFiles((prev) => prev.filter((_, i) => i !== idx));
  }

  async function handleInspect() {
    if (!selectedFiles.length) {
      setError("Select at least one accounting file to inspect.");
      return;
    }
    setInspecting(true);
    setError("");
    try {
      const res = await inspectUpload(selectedFiles);
      setUploadSession(res);
      setTableConfigs(
        (res.tables || []).map((tbl) => ({
          source_id: tbl.source_id,
          source_name: tbl.source_name,
          section_name: tbl.section_name,
          row_count: tbl.row_count,
          headers: tbl.headers || [],
          preview_rows: tbl.preview_rows || [],
          target_entity: tbl.suggested_entity || "ignore",
          column_map: { ...(tbl.suggested_mappings || {}) },
        }))
      );
      setStep(2);
    } catch (err) {
      setError(err.message || "Failed to parse uploaded file(s).");
    } finally {
      setInspecting(false);
    }
  }

  function updateTableEntity(sourceId, targetEntity) {
    setTableConfigs((prev) =>
      prev.map((tbl) => {
        if (tbl.source_id !== sourceId) return tbl;
        const spec = uploadSession?.entity_specs?.[targetEntity];
        const allowedFields = spec
          ? new Set([...spec.required, ...spec.optional])
          : new Set();
        const filteredMap = {};
        for (const [k, v] of Object.entries(tbl.column_map || {})) {
          if (allowedFields.has(k)) filteredMap[k] = v;
        }
        // Auto-match exact or close column headers when user changes entity manually
        if (spec) {
          const lowerHeaders = new Map(
            tbl.headers.map((h) => [h.trim().toLowerCase(), h])
          );
          for (const field of [...spec.required, ...spec.optional]) {
            if (!filteredMap[field] && lowerHeaders.has(field)) {
              filteredMap[field] = lowerHeaders.get(field);
            }
          }
        }
        return {
          ...tbl,
          target_entity: targetEntity,
          column_map: filteredMap,
        };
      })
    );
  }

  function updateColumnMapping(sourceId, canonicalField, sourceHeader) {
    setTableConfigs((prev) =>
      prev.map((tbl) => {
        if (tbl.source_id !== sourceId) return tbl;
        const nextMap = { ...tbl.column_map };
        if (!sourceHeader) {
          delete nextMap[canonicalField];
        } else {
          nextMap[canonicalField] = sourceHeader;
        }
        return { ...tbl, column_map: nextMap };
      })
    );
  }

  async function handleRunPipeline() {
    if (!uploadSession) return;
    setRunning(true);
    setError("");
    try {
      const payload = {
        upload_id: uploadSession.upload_id,
        mappings: tableConfigs.map((tbl) => ({
          source_id: tbl.source_id,
          target_entity: tbl.target_entity === "ignore" ? null : tbl.target_entity,
          column_map: tbl.column_map,
        })),
        as_of_date: asOfDate.trim() || null,
      };
      const result = await runUploadedPipeline(payload);
      setRunResult(result);
      setStep(3);
      if (onPipelineSuccess) {
        onPipelineSuccess(result);
      }
    } catch (err) {
      setError(err.message || "Pipeline run failed.");
    } finally {
      setRunning(false);
    }
  }

  const entitySpecs = uploadSession?.entity_specs || {};
  const hasInvoicesMapped = tableConfigs.some(
    (tbl) => tbl.target_entity === "invoices" && tbl.row_count > 0
  );

  return (
    <div className="modal-backdrop" role="presentation" onClick={handleClose}>
      <div
        className="modal-dialog upload-modal-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="upload-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <div>
            <div className="modal-title-row">
              <h2 id="upload-modal-title">Upload Accounting Data</h2>
              <span className="pill info">
                {step === 1 ? "Step 1 of 2 · Select Files" : step === 2 ? "Step 2 of 2 · Map Columns" : "Complete"}
              </span>
            </div>
            <p className="muted small">
              Load messy ERP exports into raw landing tables, run dbt reconciliation + tests, and refresh the Control Tower.
            </p>
          </div>
          <button
            type="button"
            className="modal-close-btn"
            aria-label="Close upload modal"
            onClick={handleClose}
            disabled={running || inspecting}
          >
            ×
          </button>
        </div>

        <div className="modal-body upload-modal-body">
          {error && <div className="alert error">{error}</div>}

          {step === 1 && (
            <div className="stack">
              <div
                className={`dropzone ${dragActive ? "active" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragActive(true);
                }}
                onDragLeave={() => setDragActive(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragActive(false);
                  addFiles(e.dataTransfer.files);
                }}
                onClick={() => fileInputRef.current?.click()}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    fileInputRef.current?.click();
                  }
                }}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={ACCEPTED_EXTENSIONS}
                  className="sr-only"
                  onChange={(e) => {
                    addFiles(e.target.files);
                    e.target.value = "";
                  }}
                />
                <strong className="dropzone-title">
                  Drop accounting files here or click to browse
                </strong>
                <p className="muted small">
                  Optimized for accounting exports: <strong>.xlsx</strong> (multi-sheet),{" "}
                  <strong>.dbf</strong> (FoxPro/dBase), <strong>.zip</strong> bundles,{" "}
                  <strong>.xml</strong> — plus <strong>.csv</strong> and <strong>.json</strong>.
                </p>
              </div>

              <div className="template-bar">
                <span className="muted small">Need a sample file to test right away?</span>
                <div className="pill-group">
                  <a
                    href={getUploadTemplateUrl("xlsx")}
                    download="ledgerflow_template.xlsx"
                    className="btn-secondary link-btn"
                  >
                    Download Sample .xlsx Template
                  </a>
                  <a
                    href={getUploadTemplateUrl("zip")}
                    download="ledgerflow_template.zip"
                    className="btn-secondary link-btn"
                  >
                    Download Sample .zip Pack
                  </a>
                </div>
              </div>

              {selectedFiles.length > 0 && (
                <div className="selected-files-list">
                  {selectedFiles.map((file, idx) => (
                    <div key={`${file.name}-${idx}`} className="selected-file-row">
                      <div>
                        <span className="strong">{file.name}</span>{" "}
                        <span className="muted small">
                          ({Math.max(1, Math.round(file.size / 1024))} KB)
                        </span>
                      </div>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => removeFile(idx)}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {step === 2 && (
            <div className="stack">
              <div className="asof-row">
                <label className="asof-label">
                  <span>As-Of Aging Date (optional)</span>
                  <input
                    type="date"
                    className="filter-select"
                    value={asOfDate}
                    onChange={(e) => setAsOfDate(e.target.value)}
                  />
                </label>
                <span className="muted small">
                  Leave blank to auto-detect from the latest invoice/payment date. Missing customers or SKUs referenced on invoices are synthesized automatically.
                </span>
              </div>

              {!hasInvoicesMapped && (
                <div className="alert warn">
                  Map at least one detected sheet/table to <strong>Invoices</strong> to run the pipeline.
                </div>
              )}

              {tableConfigs.map((tbl) => {
                const spec = entitySpecs[tbl.target_entity];
                const fields = spec
                  ? [
                      ...spec.required.map((name) => ({ name, required: true })),
                      ...spec.optional.map((name) => ({ name, required: false })),
                    ]
                  : [];

                return (
                  <article key={tbl.source_id} className="mapping-card">
                    <div className="mapping-card-head">
                      <div>
                        <div className="cell-main">
                          {tbl.source_name}{" "}
                          {tbl.section_name && (
                            <span className="muted small">· {tbl.section_name}</span>
                          )}
                        </div>
                        <div className="cell-sub">
                          {formatNumber(tbl.row_count)} rows · {tbl.headers.length} columns detected
                        </div>
                      </div>
                      <label className="entity-picker">
                        <span className="small muted">Target Entity</span>
                        <select
                          className="filter-select"
                          value={tbl.target_entity}
                          onChange={(e) => updateTableEntity(tbl.source_id, e.target.value)}
                        >
                          {Object.entries(ENTITY_LABELS).map(([val, label]) => (
                            <option key={val} value={val}>
                              {label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>

                    {fields.length > 0 && (
                      <div className="mapping-grid">
                        {fields.map((field) => (
                          <label key={field.name} className="mapping-field">
                            <span className="mapping-field-label">
                              {field.name}
                              {field.required && <span className="req-dot">*</span>}
                            </span>
                            <select
                              className="filter-select"
                              value={tbl.column_map[field.name] || ""}
                              onChange={(e) =>
                                updateColumnMapping(tbl.source_id, field.name, e.target.value)
                              }
                            >
                              <option value="">— Unmapped —</option>
                              {tbl.headers.map((header) => (
                                <option key={header} value={header}>
                                  {header}
                                </option>
                              ))}
                            </select>
                          </label>
                        ))}
                      </div>
                    )}

                    {tbl.preview_rows.length > 0 && (
                      <details className="preview-details">
                        <summary className="small muted">
                          Preview first {tbl.preview_rows.length} rows
                        </summary>
                        <div className="table-wrap preview-table-wrap">
                          <table className="data-table">
                            <thead>
                              <tr>
                                {tbl.headers.map((h) => (
                                  <th key={h}>{h}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody>
                              {tbl.preview_rows.map((row, rIdx) => (
                                <tr key={rIdx}>
                                  {tbl.headers.map((h) => (
                                    <td key={h}>
                                      {row[h] === null || row[h] === undefined
                                        ? "—"
                                        : typeof row[h] === "object"
                                          ? JSON.stringify(row[h])
                                          : String(row[h])}
                                    </td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </details>
                    )}
                  </article>
                );
              })}
            </div>
          )}

          {step === 3 && runResult && (
            <div className="stack">
              <div className="alert success">
                <strong>Custom dataset loaded!</strong> Batch <code>{runResult.batch_id}</code> (as of{" "}
                <strong>{runResult.as_of_date}</strong>) passed{" "}
                <strong>
                  {runResult.dbt_passed}/{runResult.dbt_total}
                </strong>{" "}
                dbt checks.
              </div>
              <div className="kpi-grid">
                {Object.entries(runResult.row_counts || {}).map(([entity, count]) => (
                  <article key={entity} className="kpi-card">
                    <span className="kpi-label">{entity}</span>
                    <strong className="kpi-value">{formatNumber(count)}</strong>
                    <span className="kpi-meta">rows loaded</span>
                  </article>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="modal-footer pagination-bar">
          {step === 1 && (
            <>
              <span className="muted small">
                Existing demo data remains untouched until you confirm Step 2.
              </span>
              <div className="pagination-actions">
                <button type="button" className="btn-secondary" onClick={handleClose}>
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={!selectedFiles.length || inspecting}
                  onClick={handleInspect}
                >
                  {inspecting ? "Inspecting..." : "Inspect & Auto-Map →"}
                </button>
              </div>
            </>
          )}

          {step === 2 && (
            <>
              <button
                type="button"
                className="btn-secondary"
                disabled={running}
                onClick={() => {
                  setError("");
                  setStep(1);
                }}
              >
                ← Back
              </button>
              <div className="pagination-actions">
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={running}
                  onClick={handleClose}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={!hasInvoicesMapped || running}
                  onClick={handleRunPipeline}
                >
                  {running ? "Running dbt Pipeline..." : "Load & Run dbt Pipeline"}
                </button>
              </div>
            </>
          )}

          {step === 3 && (
            <>
              <span className="muted small">Dashboard refreshed with your uploaded dataset.</span>
              <button type="button" className="btn-primary" onClick={handleClose}>
                Done — View Dashboard
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
