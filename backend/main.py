"""FastAPI application serving LedgerFlow receivables and pipeline analytics."""

from __future__ import annotations

import csv
import io
import os
import time
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from psycopg import sql
from pydantic import BaseModel

from backend.db import get_dataset_status, get_db, read_dbt_run_results
from backend.upload import router as upload_router
from shared.logger import get_logger

logger = get_logger(__name__)

app = FastAPI(
    title="LedgerFlow Control Tower API",
    version="0.2.0",
    description="B2B Wholesale Receivables & ELT Pipeline Control Tower API.",
)
app.include_router(upload_router)


@app.middleware("http")
async def log_http_requests(request: Request, call_next: Any) -> Any:
    """Log HTTP method, path, status code, and execution duration in ms."""
    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        duration_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "%s %s -> %d (%.2f ms)",
            request.method,
            request.url.path,
            status_code,
            duration_ms,
        )

cors_origins = os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in cors_origins if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    database: str


class AgingBucketBreakdown(BaseModel):
    """Receivables aggregate metrics for one aging bucket."""

    aging_bucket: str
    invoice_count: int
    invoiced_amount: float
    collected_amount: float
    credited_amount: float
    open_balance: float
    overdue_balance: float


class ReceivablesSummaryResponse(BaseModel):
    """Top-level receivables KPIs and aging breakdown."""

    as_of_date: str | None
    dataset_mode: str
    active_invoices: int
    total_invoiced: float
    total_collected: float
    total_credited: float
    open_balance: float
    overdue_balance: float
    overdue_pct: float
    dso: float
    period_days: int
    aging_breakdown: list[AgingBucketBreakdown]


class MonthlyTrendItem(BaseModel):
    """Monthly invoiced vs collected cash series point."""

    month: str
    invoiced_amount: float
    collected_amount: float
    invoice_count: int


class ReceivablesTrendsResponse(BaseModel):
    """Ordered monthly trend series for invoiced vs collected cash."""

    items: list[MonthlyTrendItem]


class CustomerRiskItem(BaseModel):
    """Customer exposure and credit utilization metrics."""

    customer_id: str
    customer_name: str
    city: str | None
    segment: str
    risk_tier: str
    credit_limit: float
    invoice_count: int
    invoiced_amount: float
    open_balance: float
    overdue_balance: float
    credit_utilization_pct: float


class BrokerRiskItem(BaseModel):
    """Named broker receivables and overdue exposure metrics."""

    broker_id: str
    broker_name: str
    region: str
    commission_rate: float
    is_active: bool
    invoice_count: int
    invoiced_amount: float
    open_balance: float
    overdue_balance: float
    overdue_pct: float


class DirectSalesSummary(BaseModel):
    """Receivables summary for direct house sales (broker_id IS NULL)."""

    label: str
    invoice_count: int
    invoiced_amount: float
    open_balance: float
    overdue_balance: float
    overdue_pct: float


class ReceivablesRiskResponse(BaseModel):
    """Customer and broker risk rankings with direct sales separated cleanly."""

    customers: list[CustomerRiskItem]
    brokers: list[BrokerRiskItem]
    direct_sales: DirectSalesSummary


class CustomerFilterOption(BaseModel):
    """Lightweight customer dropdown option."""

    customer_id: str
    customer_name: str


class BrokerFilterOption(BaseModel):
    """Lightweight active broker dropdown option."""

    broker_id: str
    broker_name: str
    region: str


class ReceivablesFiltersResponse(BaseModel):
    """All customer and active broker filter options for invoice drilldown."""

    customers: list[CustomerFilterOption]
    brokers: list[BrokerFilterOption]


class InvoiceItem(BaseModel):
    """Reconciled invoice row joined with customer, broker, and product labels."""

    invoice_id: str
    customer_id: str
    customer_name: str
    broker_id: str | None
    broker_name: str | None
    product_id: str
    sku: str
    product_name: str
    invoice_date: date
    due_date: date
    invoice_amount: float
    total_paid: float
    total_credited: float
    open_balance: float
    days_overdue: int
    aging_bucket: str
    is_overdue: bool
    is_direct_sale: bool
    erp_status: str


class InvoicesResponse(BaseModel):
    """Paginated invoice list response."""

    total_count: int
    limit: int
    offset: int
    items: list[InvoiceItem]


class IngestionBatchSummary(BaseModel):
    """Aggregated ingestion batch status across tables."""

    batch_id: str
    tables_count: int
    total_rows: int
    failed_tables: int
    status: str
    last_loaded_at: datetime


class IngestionTableRun(BaseModel):
    """Per-table ingestion audit log entry."""

    batch_id: str
    table_name: str
    row_count: int
    status: str
    error_message: str | None
    loaded_at: datetime


class DbtNodeResult(BaseModel):
    """Compact dbt execution entry from target/run_results.json."""

    unique_id: str
    resource_type: str
    name: str
    status: str
    execution_time: float


class DbtRunSummary(BaseModel):
    """Summary of latest dbt run/test execution."""

    available: bool
    dbt_command: str | None
    generated_at: str | None
    total: int
    passed: int
    failed: int
    warned: int
    skipped: int
    results: list[DbtNodeResult]


class PipelineHealthResponse(BaseModel):
    """Pipeline observability payload combining Postgres audit logs and dbt results."""

    as_of_date: str | None
    dataset_mode: str
    batches: list[IngestionBatchSummary]
    table_runs: list[IngestionTableRun]
    dbt: DbtRunSummary


class Scd2ChangeItem(BaseModel):
    """Attribute-level SCD Type 2 change derived from dbt snapshot history."""

    entity_type: str
    entity_id: str
    entity_name: str
    field_changed: str
    old_value: str | None
    new_value: str | None
    effective_from: datetime


class Scd2ChangesResponse(BaseModel):
    """List of SCD Type 2 attribute changes across customer and broker snapshots."""

    items: list[Scd2ChangeItem]


@app.get("/api/health", response_model=HealthResponse)
def health_check(conn: psycopg.Connection = Depends(get_db)) -> dict[str, str]:
    """Verify API and PostgreSQL database connectivity."""
    try:
        row = conn.execute("SELECT 1 AS ok").fetchone()
    except psycopg.Error as exc:
        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
    if not row or row["ok"] != 1:
        raise HTTPException(status_code=503, detail="Database health check failed")
    return {"status": "ok", "database": "connected"}


@app.get("/api/receivables/summary", response_model=ReceivablesSummaryResponse)
def receivables_summary(conn: psycopg.Connection = Depends(get_db)) -> dict[str, Any]:
    """Return top-level AR KPIs (DSO, overdue %, open balance) and aging breakdown."""
    kpi_sql = """
        SELECT
            COUNT(*)::INTEGER                                                                      AS active_invoices,
            ROUND(COALESCE(SUM(invoice_amount), 0), 2)::DOUBLE PRECISION                           AS total_invoiced,
            ROUND(COALESCE(SUM(total_paid), 0), 2)::DOUBLE PRECISION                               AS total_collected,
            ROUND(COALESCE(SUM(total_credited), 0), 2)::DOUBLE PRECISION                           AS total_credited,
            ROUND(COALESCE(SUM(open_balance), 0), 2)::DOUBLE PRECISION                             AS open_balance,
            ROUND(COALESCE(SUM(open_balance) FILTER (WHERE is_overdue), 0), 2)::DOUBLE PRECISION   AS overdue_balance,
            GREATEST(1, COALESCE((MAX(invoice_date) - MIN(invoice_date)) + 1, 1))::INTEGER         AS period_days
        FROM marts.fct_invoices
        WHERE erp_status <> 'void'
    """
    aging_sql = """
        SELECT
            aging_bucket,
            SUM(invoice_count)::INTEGER                                   AS invoice_count,
            ROUND(COALESCE(SUM(invoiced_amount), 0), 2)::DOUBLE PRECISION  AS invoiced_amount,
            ROUND(COALESCE(SUM(collected_amount), 0), 2)::DOUBLE PRECISION AS collected_amount,
            ROUND(COALESCE(SUM(credited_amount), 0), 2)::DOUBLE PRECISION  AS credited_amount,
            ROUND(COALESCE(SUM(open_balance), 0), 2)::DOUBLE PRECISION     AS open_balance,
            ROUND(COALESCE(SUM(overdue_balance), 0), 2)::DOUBLE PRECISION  AS overdue_balance
        FROM marts.fct_receivables_aging
        GROUP BY aging_bucket
        ORDER BY CASE aging_bucket
            WHEN 'paid' THEN 1
            WHEN 'current' THEN 2
            WHEN '0-30' THEN 3
            WHEN '31-60' THEN 4
            WHEN '61-90' THEN 5
            WHEN '90+' THEN 6
            ELSE 7
        END
    """
    kpis = conn.execute(kpi_sql).fetchone() or {}
    breakdown = conn.execute(aging_sql).fetchall()
    dataset_status = get_dataset_status(conn)

    total_invoiced = float(kpis.get("total_invoiced", 0.0))
    open_balance = float(kpis.get("open_balance", 0.0))
    overdue_balance = float(kpis.get("overdue_balance", 0.0))
    period_days = int(kpis.get("period_days", 1))

    overdue_pct = round((overdue_balance / open_balance) * 100, 2) if open_balance > 0 else 0.0
    dso = round((open_balance / total_invoiced) * period_days, 1) if total_invoiced > 0 else 0.0

    return {
        "as_of_date": dataset_status["as_of_date"],
        "dataset_mode": dataset_status["dataset_mode"],
        "active_invoices": int(kpis.get("active_invoices", 0)),
        "total_invoiced": total_invoiced,
        "total_collected": float(kpis.get("total_collected", 0.0)),
        "total_credited": float(kpis.get("total_credited", 0.0)),
        "open_balance": open_balance,
        "overdue_balance": overdue_balance,
        "overdue_pct": overdue_pct,
        "dso": dso,
        "period_days": period_days,
        "aging_breakdown": breakdown,
    }


@app.get("/api/receivables/trends", response_model=ReceivablesTrendsResponse)
def receivables_trends(conn: psycopg.Connection = Depends(get_db)) -> dict[str, Any]:
    """Return monthly invoiced vs settled cash totals ordered chronologically."""
    trends_sql = """
        WITH monthly_invoices AS (
            SELECT
                DATE_TRUNC('month', invoice_date)::DATE                      AS month_start,
                COUNT(*)::INTEGER                                            AS invoice_count,
                ROUND(COALESCE(SUM(invoice_amount), 0), 2)::DOUBLE PRECISION AS invoiced_amount
            FROM marts.fct_invoices
            WHERE erp_status <> 'void'
            GROUP BY DATE_TRUNC('month', invoice_date)::DATE
        ),
        monthly_payments AS (
            SELECT
                DATE_TRUNC('month', payment_date)::DATE                      AS month_start,
                ROUND(COALESCE(SUM(amount_paid), 0), 2)::DOUBLE PRECISION    AS collected_amount
            FROM staging.stg_payments
            WHERE payment_status = 'settled'
            GROUP BY DATE_TRUNC('month', payment_date)::DATE
        )
        SELECT
            TO_CHAR(COALESCE(mi.month_start, mp.month_start), 'YYYY-MM')     AS month,
            COALESCE(mi.invoiced_amount, 0.0)::DOUBLE PRECISION              AS invoiced_amount,
            COALESCE(mp.collected_amount, 0.0)::DOUBLE PRECISION             AS collected_amount,
            COALESCE(mi.invoice_count, 0)::INTEGER                           AS invoice_count
        FROM monthly_invoices AS mi
        FULL OUTER JOIN monthly_payments AS mp
            ON mi.month_start = mp.month_start
        ORDER BY COALESCE(mi.month_start, mp.month_start) ASC
    """
    return {"items": conn.execute(trends_sql).fetchall()}


@app.get("/api/receivables/risk", response_model=ReceivablesRiskResponse)
def receivables_risk(
    limit: int = Query(default=10, ge=1, le=50),
    conn: psycopg.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return top risky customers, named brokers, and separated direct sales exposure."""
    customer_sql = """
        SELECT
            c.customer_id,
            c.customer_name,
            c.city,
            c.segment,
            c.risk_tier,
            ROUND(c.credit_limit, 2)::DOUBLE PRECISION                                                AS credit_limit,
            COUNT(f.invoice_id)::INTEGER                                                              AS invoice_count,
            ROUND(COALESCE(SUM(f.invoice_amount), 0), 2)::DOUBLE PRECISION                            AS invoiced_amount,
            ROUND(COALESCE(SUM(f.open_balance), 0), 2)::DOUBLE PRECISION                              AS open_balance,
            ROUND(COALESCE(SUM(f.open_balance) FILTER (WHERE f.is_overdue), 0), 2)::DOUBLE PRECISION  AS overdue_balance,
            COALESCE(
                ROUND((COALESCE(SUM(f.open_balance), 0) / NULLIF(c.credit_limit, 0)) * 100, 2),
                0
            )::DOUBLE PRECISION AS credit_utilization_pct
        FROM marts.dim_customers AS c
        LEFT JOIN marts.fct_invoices AS f
            ON c.customer_id = f.customer_id
           AND f.erp_status <> 'void'
        GROUP BY
            c.customer_id, c.customer_name, c.city, c.segment, c.risk_tier, c.credit_limit
        ORDER BY overdue_balance DESC, open_balance DESC, c.customer_id ASC
        LIMIT %s
    """
    broker_sql = """
        SELECT
            b.broker_id,
            b.broker_name,
            b.region,
            b.commission_rate::DOUBLE PRECISION                                                       AS commission_rate,
            b.is_active,
            COUNT(f.invoice_id)::INTEGER                                                              AS invoice_count,
            ROUND(COALESCE(SUM(f.invoice_amount), 0), 2)::DOUBLE PRECISION                            AS invoiced_amount,
            ROUND(COALESCE(SUM(f.open_balance), 0), 2)::DOUBLE PRECISION                              AS open_balance,
            ROUND(COALESCE(SUM(f.open_balance) FILTER (WHERE f.is_overdue), 0), 2)::DOUBLE PRECISION  AS overdue_balance,
            COALESCE(
                ROUND(
                    (COALESCE(SUM(f.open_balance) FILTER (WHERE f.is_overdue), 0)
                     / NULLIF(COALESCE(SUM(f.open_balance), 0), 0)) * 100,
                    2
                ),
                0
            )::DOUBLE PRECISION AS overdue_pct
        FROM marts.dim_brokers AS b
        LEFT JOIN marts.fct_invoices AS f
            ON b.broker_id = f.broker_id
           AND f.erp_status <> 'void'
        GROUP BY
            b.broker_id, b.broker_name, b.region, b.commission_rate, b.is_active
        ORDER BY overdue_balance DESC, open_balance DESC, b.broker_id ASC
        LIMIT %s
    """
    direct_sql = """
        SELECT
            'Direct House Sales'                                                                      AS label,
            COUNT(invoice_id)::INTEGER                                                                AS invoice_count,
            ROUND(COALESCE(SUM(invoice_amount), 0), 2)::DOUBLE PRECISION                              AS invoiced_amount,
            ROUND(COALESCE(SUM(open_balance), 0), 2)::DOUBLE PRECISION                                AS open_balance,
            ROUND(COALESCE(SUM(open_balance) FILTER (WHERE is_overdue), 0), 2)::DOUBLE PRECISION    AS overdue_balance,
            COALESCE(
                ROUND(
                    (COALESCE(SUM(open_balance) FILTER (WHERE is_overdue), 0)
                     / NULLIF(COALESCE(SUM(open_balance), 0), 0)) * 100,
                    2
                ),
                0
            )::DOUBLE PRECISION AS overdue_pct
        FROM marts.fct_invoices
        WHERE erp_status <> 'void'
          AND broker_id IS NULL
    """
    return {
        "customers": conn.execute(customer_sql, (limit,)).fetchall(),
        "brokers": conn.execute(broker_sql, (limit,)).fetchall(),
        "direct_sales": conn.execute(direct_sql).fetchone(),
    }


@app.get("/api/receivables/filters", response_model=ReceivablesFiltersResponse)
def receivables_filters(conn: psycopg.Connection = Depends(get_db)) -> dict[str, Any]:
    """Return all customer and active broker options for invoice filter dropdowns."""
    customers_sql = """
        SELECT customer_id, customer_name
        FROM marts.dim_customers
        ORDER BY customer_name ASC, customer_id ASC
    """
    brokers_sql = """
        SELECT broker_id, broker_name, region
        FROM marts.dim_brokers
        WHERE is_active = TRUE
        ORDER BY broker_name ASC, broker_id ASC
    """
    return {
        "customers": conn.execute(customers_sql).fetchall(),
        "brokers": conn.execute(brokers_sql).fetchall(),
    }


INVOICE_EXPORT_FIELDS: tuple[str, ...] = (
    "invoice_id",
    "customer_id",
    "customer_name",
    "broker_id",
    "broker_name",
    "product_id",
    "sku",
    "product_name",
    "invoice_date",
    "due_date",
    "invoice_amount",
    "total_paid",
    "total_credited",
    "open_balance",
    "days_overdue",
    "aging_bucket",
    "is_overdue",
    "is_direct_sale",
    "erp_status",
)


def _build_invoice_where(
    aging_bucket: str | None = None,
    customer_id: str | None = None,
    broker_id: str | None = None,
    overdue_only: bool = False,
    include_void: bool = False,
) -> tuple[sql.SQL | sql.Composed, list[Any]]:
    """Build parameterized WHERE clause and bound params shared by /api/invoices and export."""
    conditions: list[sql.Composed] = []
    params: list[Any] = []

    if not include_void:
        conditions.append(sql.SQL("f.erp_status <> %s"))
        params.append("void")
    if aging_bucket:
        conditions.append(sql.SQL("f.aging_bucket = %s"))
        params.append(aging_bucket)
    if customer_id:
        conditions.append(sql.SQL("f.customer_id = %s"))
        params.append(customer_id)
    if broker_id == "DIRECT":
        conditions.append(sql.SQL("f.broker_id IS NULL"))
    elif broker_id:
        conditions.append(sql.SQL("f.broker_id = %s"))
        params.append(broker_id)
    if overdue_only:
        conditions.append(sql.SQL("f.is_overdue = TRUE"))

    where_clause = (
        sql.SQL("WHERE ") + sql.SQL(" AND ").join(conditions)
        if conditions
        else sql.SQL("")
    )
    return where_clause, params


def _invoice_select_query(where_clause: sql.SQL | sql.Composed, paginate: bool) -> sql.Composed:
    """Build the shared invoice SELECT query with optional LIMIT/OFFSET pagination."""
    limit_clause = sql.SQL("LIMIT %s OFFSET %s") if paginate else sql.SQL("")
    return sql.SQL(
        """
        SELECT
            f.invoice_id,
            f.customer_id,
            c.customer_name,
            f.broker_id,
            b.broker_name,
            f.product_id,
            p.sku,
            p.product_name,
            f.invoice_date,
            f.due_date,
            ROUND(f.invoice_amount, 2)::DOUBLE PRECISION  AS invoice_amount,
            ROUND(f.total_paid, 2)::DOUBLE PRECISION      AS total_paid,
            ROUND(f.total_credited, 2)::DOUBLE PRECISION  AS total_credited,
            ROUND(f.open_balance, 2)::DOUBLE PRECISION    AS open_balance,
            f.days_overdue,
            f.aging_bucket,
            f.is_overdue,
            f.is_direct_sale,
            f.erp_status
        FROM marts.fct_invoices AS f
        INNER JOIN marts.dim_customers AS c ON f.customer_id = c.customer_id
        LEFT JOIN marts.dim_brokers AS b    ON f.broker_id = b.broker_id
        INNER JOIN marts.dim_products AS p  ON f.product_id = p.product_id
        {where}
        ORDER BY f.days_overdue DESC, f.open_balance DESC, f.invoice_date DESC, f.invoice_id ASC
        {limit_clause}
        """
    ).format(where=where_clause, limit_clause=limit_clause)


def _iter_invoice_csv(rows: list[dict[str, Any]]) -> Iterator[str]:
    """Stream invoice rows incrementally as CSV text."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=INVOICE_EXPORT_FIELDS, extrasaction="ignore")
    writer.writeheader()
    yield buffer.getvalue()
    buffer.seek(0)
    buffer.truncate(0)

    for row in rows:
        writer.writerow(row)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)


@app.get("/api/invoices", response_model=InvoicesResponse)
def list_invoices(
    aging_bucket: str | None = None,
    customer_id: str | None = None,
    broker_id: str | None = None,
    overdue_only: bool = False,
    include_void: bool = False,
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: psycopg.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return paginated, filterable reconciled invoices with total_count."""
    where_clause, params = _build_invoice_where(
        aging_bucket=aging_bucket,
        customer_id=customer_id,
        broker_id=broker_id,
        overdue_only=overdue_only,
        include_void=include_void,
    )
    count_query = sql.SQL(
        "SELECT COUNT(*)::INTEGER AS total_count FROM marts.fct_invoices AS f {where}"
    ).format(where=where_clause)
    items_query = _invoice_select_query(where_clause, paginate=True)

    total_row = conn.execute(count_query, params).fetchone()
    total_count = int(total_row["total_count"]) if total_row else 0
    items = conn.execute(items_query, [*params, limit, offset]).fetchall()

    return {
        "total_count": total_count,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@app.get("/api/invoices/export")
def export_invoices_csv(
    aging_bucket: str | None = None,
    customer_id: str | None = None,
    broker_id: str | None = None,
    overdue_only: bool = False,
    include_void: bool = False,
    conn: psycopg.Connection = Depends(get_db),
) -> StreamingResponse:
    """Stream all filtered reconciled invoices as a downloadable CSV attachment."""
    where_clause, params = _build_invoice_where(
        aging_bucket=aging_bucket,
        customer_id=customer_id,
        broker_id=broker_id,
        overdue_only=overdue_only,
        include_void=include_void,
    )
    export_query = _invoice_select_query(where_clause, paginate=False)
    rows = conn.execute(export_query, params).fetchall()
    return StreamingResponse(
        _iter_invoice_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ledgerflow_invoices.csv"'},
    )


@app.get("/api/pipeline/health", response_model=PipelineHealthResponse)
def pipeline_health(conn: psycopg.Connection = Depends(get_db)) -> dict[str, Any]:
    """Return ingestion batch history and latest dbt run/test summary."""
    batches_sql = """
        SELECT
            batch_id,
            COUNT(*)::INTEGER                                           AS tables_count,
            COALESCE(SUM(row_count), 0)::INTEGER                        AS total_rows,
            COUNT(*) FILTER (WHERE status <> 'success')::INTEGER        AS failed_tables,
            CASE
                WHEN COUNT(*) FILTER (WHERE status <> 'success') > 0 THEN 'failed'
                ELSE 'success'
            END                                                         AS status,
            MAX(loaded_at)                                              AS last_loaded_at
        FROM raw.ingestion_batches
        GROUP BY batch_id
        ORDER BY MAX(loaded_at) DESC, batch_id DESC
    """
    table_runs_sql = """
        SELECT
            batch_id,
            table_name,
            row_count,
            status,
            error_message,
            loaded_at
        FROM raw.ingestion_batches
        ORDER BY loaded_at DESC, batch_id DESC, table_name ASC
    """
    dataset_status = get_dataset_status(conn)
    return {
        "as_of_date": dataset_status["as_of_date"],
        "dataset_mode": dataset_status["dataset_mode"],
        "batches": conn.execute(batches_sql).fetchall(),
        "table_runs": conn.execute(table_runs_sql).fetchall(),
        "dbt": read_dbt_run_results(),
    }


@app.get("/api/pipeline/scd2-changes", response_model=Scd2ChangesResponse)
def pipeline_scd2_changes(conn: psycopg.Connection = Depends(get_db)) -> dict[str, Any]:
    """Return attribute-level SCD Type 2 changes from customer and broker snapshots using LAG()."""
    scd2_sql = """
        WITH customer_versions AS (
            SELECT
                customer_id,
                customer_name,
                credit_limit,
                risk_tier,
                payment_terms_days,
                dbt_valid_from,
                LAG(credit_limit) OVER (PARTITION BY customer_id ORDER BY dbt_valid_from)       AS prev_credit_limit,
                LAG(risk_tier) OVER (PARTITION BY customer_id ORDER BY dbt_valid_from)          AS prev_risk_tier,
                LAG(payment_terms_days) OVER (PARTITION BY customer_id ORDER BY dbt_valid_from) AS prev_payment_terms_days,
                ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY dbt_valid_from)            AS version_num
            FROM snapshots.snap_customers
        ),
        customer_changes AS (
            SELECT
                'customer'::TEXT       AS entity_type,
                customer_id            AS entity_id,
                customer_name          AS entity_name,
                diff.field_changed,
                diff.old_value,
                diff.new_value,
                dbt_valid_from         AS effective_from
            FROM customer_versions
            CROSS JOIN LATERAL (
                VALUES
                    ('credit_limit', prev_credit_limit::TEXT, credit_limit::TEXT),
                    ('risk_tier', prev_risk_tier::TEXT, risk_tier::TEXT),
                    ('payment_terms_days', prev_payment_terms_days::TEXT, payment_terms_days::TEXT)
            ) AS diff(field_changed, old_value, new_value)
            WHERE version_num > 1
              AND diff.old_value IS DISTINCT FROM diff.new_value
        ),
        broker_versions AS (
            SELECT
                broker_id,
                broker_name,
                commission_rate,
                region,
                is_active,
                dbt_valid_from,
                LAG(commission_rate) OVER (PARTITION BY broker_id ORDER BY dbt_valid_from) AS prev_commission_rate,
                LAG(region) OVER (PARTITION BY broker_id ORDER BY dbt_valid_from)          AS prev_region,
                LAG(is_active) OVER (PARTITION BY broker_id ORDER BY dbt_valid_from)       AS prev_is_active,
                ROW_NUMBER() OVER (PARTITION BY broker_id ORDER BY dbt_valid_from)      AS version_num
            FROM snapshots.snap_brokers
        ),
        broker_changes AS (
            SELECT
                'broker'::TEXT         AS entity_type,
                broker_id              AS entity_id,
                broker_name            AS entity_name,
                diff.field_changed,
                diff.old_value,
                diff.new_value,
                dbt_valid_from         AS effective_from
            FROM broker_versions
            CROSS JOIN LATERAL (
                VALUES
                    ('commission_rate', prev_commission_rate::TEXT, commission_rate::TEXT),
                    ('region', prev_region::TEXT, region::TEXT),
                    ('is_active', prev_is_active::TEXT, is_active::TEXT)
            ) AS diff(field_changed, old_value, new_value)
            WHERE version_num > 1
              AND diff.old_value IS DISTINCT FROM diff.new_value
        )
        SELECT
            entity_type,
            entity_id,
            entity_name,
            field_changed,
            old_value,
            new_value,
            effective_from
        FROM (
            SELECT * FROM customer_changes
            UNION ALL
            SELECT * FROM broker_changes
        ) AS all_changes
        ORDER BY effective_from DESC, entity_type ASC, entity_id ASC, field_changed ASC
    """
    return {"items": conn.execute(scd2_sql).fetchall()}
