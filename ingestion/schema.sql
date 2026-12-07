-- Raw ELT landing schema for LedgerFlow.
-- Columns stay TEXT (plus JSONB for nested metadata) so messy ERP dumps land reliably
-- before dbt staging handles casting, trimming, and deduplication.

CREATE SCHEMA IF NOT EXISTS raw;

CREATE TABLE IF NOT EXISTS raw.ingestion_batches (
    batch_id      TEXT NOT NULL,
    table_name    TEXT NOT NULL,
    source_file   TEXT NOT NULL,
    row_count     INTEGER NOT NULL,
    status        TEXT NOT NULL,
    error_message TEXT,
    loaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (batch_id, table_name)
);

CREATE TABLE IF NOT EXISTS raw.brokers (
    broker_id       TEXT,
    broker_name     TEXT,
    region          TEXT,
    commission_rate TEXT,
    is_active       TEXT,
    updated_at      TEXT,
    _batch_id       TEXT NOT NULL,
    _source_file    TEXT NOT NULL,
    _loaded_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw.products (
    product_id      TEXT,
    sku             TEXT,
    product_name    TEXT,
    category        TEXT,
    unit_of_measure TEXT,
    base_unit_price TEXT,
    is_active       TEXT,
    updated_at      TEXT,
    _batch_id       TEXT NOT NULL,
    _source_file    TEXT NOT NULL,
    _loaded_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw.customers (
    customer_id        TEXT,
    default_broker_id  TEXT,
    customer_name      TEXT,
    city               TEXT,
    segment            TEXT,
    payment_terms_days TEXT,
    credit_limit       TEXT,
    risk_tier          TEXT,
    updated_at         TEXT,
    _batch_id          TEXT NOT NULL,
    _source_file       TEXT NOT NULL,
    _loaded_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw.invoices (
    invoice_id     TEXT,
    customer_id    TEXT,
    broker_id      TEXT,
    product_id     TEXT,
    invoice_date   TEXT,
    due_date       TEXT,
    quantity       TEXT,
    unit_price     TEXT,
    invoice_amount TEXT,
    status         TEXT,
    updated_at     TEXT,
    _batch_id      TEXT NOT NULL,
    _source_file   TEXT NOT NULL,
    _loaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw.payments (
    payment_id     TEXT,
    invoice_id     TEXT,
    customer_id    TEXT,
    payment_date   TEXT,
    amount_paid    TEXT,
    payment_method TEXT,
    payment_status TEXT,
    metadata       JSONB,
    updated_at     TEXT,
    _batch_id      TEXT NOT NULL,
    _source_file   TEXT NOT NULL,
    _loaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS raw.credit_notes (
    credit_note_id TEXT,
    invoice_id     TEXT,
    customer_id    TEXT,
    credit_date    TEXT,
    credit_amount  TEXT,
    reason         TEXT,
    status         TEXT,
    updated_at     TEXT,
    _batch_id      TEXT NOT NULL,
    _source_file   TEXT NOT NULL,
    _loaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
