import { useCallback, useEffect, useState } from "react";
import { getHealth, getPipelineHealth, resetDemoDataset } from "./api.js";
import PipelineHealthView from "./components/PipelineHealthView.jsx";
import ReceivablesView from "./components/ReceivablesView.jsx";
import UploadModal from "./components/UploadModal.jsx";

export default function App() {
  const [activeTab, setActiveTab] = useState("receivables");
  const [reloadTick, setReloadTick] = useState(0);
  const [uploadOpen, setUploadOpen] = useState(false);

  const [apiError, setApiError] = useState("");
  const [datasetMeta, setDatasetMeta] = useState({
    datasetMode: "demo",
    asOfDate: "",
    dbt: null,
  });
  const [resetting, setResetting] = useState(false);

  const fetchNavbarStatus = useCallback(() => {
    Promise.all([getHealth(), getPipelineHealth()])
      .then(([, healthRes]) => {
        setApiError("");
        setDatasetMeta({
          datasetMode: healthRes.dataset_mode || "demo",
          asOfDate: healthRes.as_of_date || "",
          dbt: healthRes.dbt || null,
        });
      })
      .catch((err) => {
        setApiError(
          err.message || "Unable to reach FastAPI backend. Ensure uvicorn is running on port 8000."
        );
      });
  }, []);

  useEffect(() => {
    fetchNavbarStatus();
  }, [fetchNavbarStatus, reloadTick]);

  function triggerGlobalRefresh() {
    setReloadTick((prev) => prev + 1);
  }

  async function handleResetDemo() {
    setResetting(true);
    setApiError("");
    try {
      await resetDemoDataset();
      triggerGlobalRefresh();
    } catch (err) {
      setApiError(err.message || "Failed to reset to synthetic demo dataset.");
    } finally {
      setResetting(false);
    }
  }

  const dbt = datasetMeta.dbt;
  let qualityLabel = "Pipeline & Quality";
  if (dbt?.available) {
    qualityLabel =
      dbt.failed === 0
        ? `Pipeline & Quality · ${dbt.passed}/${dbt.total} ✓`
        : `Pipeline & Quality · ${dbt.failed} failed`;
  }

  const datasetLabel =
    datasetMeta.datasetMode === "custom" ? "Custom Upload" : "Demo Dataset";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1 className="brand-title">LedgerFlow</h1>
          <span className="brand-subtitle">
            B2B Wholesale Receivables &amp; ELT Control Tower
          </span>
        </div>

        <div className="topbar-controls">
          <nav className="tab-nav" aria-label="Control tower views">
            <button
              type="button"
              className={`tab-btn ${activeTab === "receivables" ? "active" : ""}`}
              onClick={() => setActiveTab("receivables")}
            >
              Receivables Control Tower
            </button>
            <button
              type="button"
              className={`tab-btn nav-secondary-pill ${
                activeTab === "pipeline" ? "active" : ""
              }`}
              onClick={() => setActiveTab("pipeline")}
            >
              {qualityLabel}
            </button>
          </nav>

          <span
            className={`dataset-badge ${
              datasetMeta.datasetMode === "custom" ? "custom" : "demo"
            }`}
          >
            {datasetLabel}
            {datasetMeta.asOfDate ? ` · As of ${datasetMeta.asOfDate}` : ""}
          </span>

          {datasetMeta.datasetMode === "custom" && (
            <button
              type="button"
              className="btn-secondary"
              onClick={handleResetDemo}
              disabled={resetting}
            >
              {resetting ? "Resetting..." : "Reset to Demo"}
            </button>
          )}

          <button
            type="button"
            className="btn-primary"
            onClick={() => setUploadOpen(true)}
          >
            + Upload Data
          </button>
        </div>
      </header>

      <main className="main-content">
        {apiError && <div className="alert error top-alert">{apiError}</div>}
        {activeTab === "receivables" ? (
          <ReceivablesView refreshKey={reloadTick} />
        ) : (
          <PipelineHealthView
            refreshKey={reloadTick}
            onRefreshParent={fetchNavbarStatus}
          />
        )}
      </main>

      <UploadModal
        isOpen={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onPipelineSuccess={() => triggerGlobalRefresh()}
      />
    </div>
  );
}
