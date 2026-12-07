# LedgerFlow — B2B Wholesale Receivables & ELT Control Tower

**LedgerFlow** is a local-first, production-structured analytics engineering project that models a B2B wholesale distributor's accounts receivable pipeline—from messy ERP dumps and multi-format accounting uploads through PostgreSQL `raw` landing, **dbt** layered modeling (`staging` → `snapshots` → `intermediate` → `marts`), a **FastAPI** REST layer, and a **React + Vite** Control Tower UI.

> **100% Synthetic Data:** All customers, brokers, products, invoices, payments, and credit notes in the built-in dataset are deterministically generated synthetic data (`ingestion/generate_data.py`). Zero real company or customer data is included.

---

## Architecture

```mermaid
flowchart LR
    GEN["Python Synthetic ERP Generator<br/>(2 batches · 100% synthetic)"] --> RAW_FILES["data/raw/<batch_date>/<br/>CSVs + nested JSON"]
    UPL["Multi-Format Upload (.xlsx, .dbf, .zip, .xml, .csv, .json)<br/>ingestion/parsers.py + backend/upload.py"] --> NORM["Normalized Batch + Auto-Mapped Entities"]
    RAW_FILES --> LOAD["ingestion/load_raw.py<br/>Idempotent EL + Audit Log"]
    NORM --> LOAD
    LOAD --> PG_RAW[("PostgreSQL: raw.*<br/>TEXT + JSONB + ingestion_batches")]

    PG_RAW --> STG["dbt staging (views)<br/>Trim, cast, JSONB extract, dedupe"]
    STG --> SNAP["dbt snapshots (SCD Type 2)<br/>snap_customers, snap_brokers"]
    STG --> INT["dbt intermediate (ephemeral)<br/>int_invoice_reconciliation + aging macro"]
    SNAP --> MARTS[("dbt marts (tables + incremental)<br/>dim_customers, dim_brokers, dim_products<br/>fct_invoices, fct_receivables_aging")]
    INT --> MARTS

    MARTS --> API["FastAPI (backend/)<br/>KPIs, Trends, Risk, Invoices + CSV Export,<br/>SCD2 Log, Upload & Demo Reset"]
    PG_RAW --> API
    SNAP --> API
    DBT_JSON["dbt target/run_results.json"] --> API
    API --> UI["React + Vite Control Tower (frontend/)<br/>Receivables View, Invoice Modal,<br/>Upload & Mapping Modal, Pipeline & Quality"]
```

---

## Features

- **Receivables Control Tower:** KPI strip (Total Invoiced, Collected Cash & Credits, Open Receivables, Overdue Share %, DSO), interactive **Monthly Invoiced vs. Collected** trend chart, clickable **Aging Breakdown** bars (`paid`, `current`, `0-30`, `31-60`, `61-90`, `90+`), and matched-height **Top Risky Customers** & **Broker Risk / Direct House Sales** panels with plain-English hover tooltips (`InfoTooltip.jsx`).
- **Invoice Drilldown Modal & CSV Export (`InvoiceModal.jsx`):** Multi-filter modal (Aging Bucket, full Customer & Broker/Direct dropdowns, Overdue toggle, removable filter pills, pagination) plus **Download CSV** streaming matching rows from `GET /api/invoices/export`.
- **Multi-Format Accounting Uploader (`UploadModal.jsx` + `ingestion/parsers.py` + `backend/upload.py`):**
  - Supports `.xlsx` (multi-sheet), `.dbf`, `.zip` (with strict Zip Slip path-traversal, symlink, entry-count, and uncompressed-size guards), `.xml` (disallowing `<!DOCTYPE`/`<!ENTITY>`), `.csv`, and `.json`.
  - CamelCase and accounting-alias column auto-mapping (`InvoiceNo` → `invoice_id`, `party_name` → `customer_name`, `StockCode` → `sku`, `grand_total` → `invoice_amount`, etc.) with 5-row data previews and 1-click downloadable `.xlsx` / `.zip` sample templates.
  - Validates dates, decimals, references, and accounting invariants *before* resetting schemas, synthesizes missing `customers`/`products`/`brokers` for invoices-only uploads, runs `dbt snapshot` + `dbt run --full-refresh` + `dbt test`, and offers **Reset to Demo** (`POST /api/pipeline/reset`) to restore the 2-batch synthetic dataset anytime.
- **Pipeline & Quality Tab (`PipelineHealthView.jsx`):** 4-stage pipeline flow strip, `raw.ingestion_batches` audit history, **SCD Type 2 Change Log** powered by SQL `LAG()` over `snap_customers` and `snap_brokers`, and categorized `dbt` test results (`Uniqueness & Nulls`, `Foreign Keys`, `Accepted Values`, `Accounting Rules`).

---

## Project Structure

- `ingestion/` — Deterministic messy ERP generator (`generate_data.py`), multi-format accounting parsers & alias mapper (`parsers.py`), PostgreSQL raw DDL (`schema.sql`), and idempotent loader (`load_raw.py`).
- `dbt_ledgerflow/` — dbt Core (`dbt-postgres`) project:
  - `models/staging/` — 6 deduplicated, normalized views + `sources.yml` + schema tests.
  - `snapshots/` — SCD Type 2 history (`snap_customers`, `snap_brokers`).
  - `models/intermediate/` — `int_invoice_reconciliation` + `macros/aging_bucket.sql`.
  - `models/marts/` — `dim_customers`, `dim_brokers`, `dim_products`, incremental `fct_invoices`, `fct_receivables_aging`, plus custom singular accounting tests (84 dbt tests total).
- `backend/` — FastAPI REST API (`main.py`, `db.py`, `upload.py`) serving receivables KPIs, trends, risk rankings, paginated invoices + CSV export, SCD2 diffs, pipeline observability, templates, uploads, and demo resets.
- `shared/` — Lightweight stdlib structured logger (`logger.py`) writing formatted logs to console and rotating `logs/ledgerflow.log` (respecting `LOG_LEVEL`), paired with FastAPI HTTP request timing middleware.
- `frontend/` — React + Vite + plain CSS Control Tower (`App.jsx`, `ReceivablesView.jsx`, `PipelineHealthView.jsx`, `InvoiceModal.jsx`, `UploadModal.jsx`, `InfoTooltip.jsx`).
- `scripts/` — Two-batch replay (`run_pipeline.sh`) and one-command local startup (`start_local.sh` with `--skip-pipeline`).
- `tests/` — `pytest` + `unittest` suites covering data generation invariants, multi-format parsing & ZIP security, PostgreSQL loader idempotency, structured logging, API endpoints, and the upload → dbt → reset lifecycle.

---

## Key Engineering Decisions

1. **Schema-on-Read `raw` Landing (`TEXT` + `JSONB`):**
   `raw.*` tables keep source columns as `TEXT` (and `metadata` as `JSONB`) with no primary keys, accompanied by `_batch_id`, `_source_file`, `_loaded_at`, and `raw.ingestion_batches`. Messy casing, whitespace, and accidental duplicates never crash ingestion; deduplication and type casting live cleanly in `staging`.
2. **Exact Monetary Arithmetic (`Decimal` + `NUMERIC(12,2)`):**
   Python uses `decimal.Decimal` quantized to `0.01` and serializes amounts as strings in JSON so IEEE-754 floats never corrupt totals. PostgreSQL models cast to `NUMERIC(12,2)` and API SQL aggregates apply explicit `ROUND(..., 2)`.
3. **Pre-Aggregated Joins to Prevent Fan-Out (`int_invoice_reconciliation`):**
   Because one invoice can have multiple partial payments (`settled`, `pending`, `failed`) and credit notes (`approved`, `cancelled`), `int_invoice_reconciliation` aggregates payments and credit notes per `invoice_id` *before* joining back to `stg_invoices`—preventing revenue double-counting and isolating direct sales (`broker_id IS NULL`).
4. **SCD Type 2 History (`snap_customers`, `snap_brokers`):**
   Tracks changes to customer `credit_limit`, `risk_tier`, and `payment_terms_days` (and broker `commission_rate`) across batches, while `invoices.due_date` preserves point-in-time terms so historical aging is never retroactively rewritten.
5. **Timestamp-Consistent Incremental Fact (`fct_invoices`):**
   Uses `delete+insert` on `unique_key='invoice_id'` filtered by `last_activity_at` (`GREATEST` across invoice, payment, and credit-note `TIMESTAMPTZ` `updated_at` timestamps) so late-arriving payments update existing invoices cleanly without full-table rebuilds.

---

## Quickstart

### Option 1: Docker Compose (Recommended)

Requires Docker + Docker Compose:

```bash
docker compose up --build
```

What happens automatically:
1. `db` (`postgres:15-alpine`) initializes on host port `${POSTGRES_HOST_PORT:-5433}:5432` (avoiding collisions with local PostgreSQL on `5432`) and passes its health check.
2. `pipeline` generates synthetic batches, replays `2026-11-24` and `2026-11-25` through `ingestion.load_raw`, runs `dbt snapshot`, `dbt run`, and `dbt test`, writing `run_results.json` to the shared `dbt_target` volume.
3. `backend` waits for `pipeline` (`service_completed_successfully`) and starts FastAPI on port `8000` with the shared `dbt_target` volume mounted read-write at `/app/dbt_ledgerflow/target` so Dockerized custom uploads and demo resets can execute `dbt` and refresh `run_results.json`.
4. `frontend` serves the React UI on **`http://localhost:5173`** and proxies `/api/*` to `backend`.

### Option 2: Local Development (macOS / Linux)

Prerequisites: **Python 3.12+**, **PostgreSQL 15+**, **Node.js 20+**.

#### One-Command Local Startup (Recommended)

```bash
# 1. Create virtualenv & install dependencies (first time only)
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Verify DB, run ingestion + dbt pipeline, and start FastAPI + React
./scripts/start_local.sh

# Or skip the pipeline when launching servers quickly:
./scripts/start_local.sh --skip-pipeline
```

#### Manual Step-by-Step

```bash
# 1. Create database & run the two-batch ingestion + dbt replay
createdb ledgerflow
./scripts/run_pipeline.sh

# 2. Run the full test suite
pytest -v

# 3. Start backend API (terminal 1)
uvicorn backend.main:app --reload

# 4. Start React Control Tower (terminal 2)
cd frontend && npm install && npm run dev
```

Open **`http://localhost:5173`** in your browser (API docs available at `http://127.0.0.1:8000/docs`).
