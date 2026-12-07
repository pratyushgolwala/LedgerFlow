"""PostgreSQL raw schema loader with idempotency and batch audit logging."""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from shared.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class TableSpec:
    """Metadata describing how one raw file maps into its PostgreSQL raw table."""

    table_name: str
    filename: str
    file_format: str
    columns: tuple[str, ...]


TABLE_SPECS: tuple[TableSpec, ...] = (
    TableSpec(
        table_name="brokers",
        filename="brokers.csv",
        file_format="csv",
        columns=("broker_id", "broker_name", "region", "commission_rate", "is_active", "updated_at"),
    ),
    TableSpec(
        table_name="products",
        filename="products.csv",
        file_format="csv",
        columns=(
            "product_id",
            "sku",
            "product_name",
            "category",
            "unit_of_measure",
            "base_unit_price",
            "is_active",
            "updated_at",
        ),
    ),
    TableSpec(
        table_name="customers",
        filename="customers.csv",
        file_format="csv",
        columns=(
            "customer_id",
            "default_broker_id",
            "customer_name",
            "city",
            "segment",
            "payment_terms_days",
            "credit_limit",
            "risk_tier",
            "updated_at",
        ),
    ),
    TableSpec(
        table_name="invoices",
        filename="invoices.csv",
        file_format="csv",
        columns=(
            "invoice_id",
            "customer_id",
            "broker_id",
            "product_id",
            "invoice_date",
            "due_date",
            "quantity",
            "unit_price",
            "invoice_amount",
            "status",
            "updated_at",
        ),
    ),
    TableSpec(
        table_name="payments",
        filename="payments.json",
        file_format="json",
        columns=(
            "payment_id",
            "invoice_id",
            "customer_id",
            "payment_date",
            "amount_paid",
            "payment_method",
            "payment_status",
            "metadata",
            "updated_at",
        ),
    ),
    TableSpec(
        table_name="credit_notes",
        filename="credit_notes.json",
        file_format="json",
        columns=(
            "credit_note_id",
            "invoice_id",
            "customer_id",
            "credit_date",
            "credit_amount",
            "reason",
            "status",
            "updated_at",
        ),
    ),
)

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().with_name("schema.sql")


def default_dsn() -> str:
    """Return DATABASE_URL from env or a local PostgreSQL connection string."""
    env_url = os.environ.get("DATABASE_URL")
    if env_url:
        return env_url
    return f"postgresql://{getpass.getuser()}@localhost:5432/ledgerflow"


def apply_schema(conn: psycopg.Connection, schema_path: Path = DEFAULT_SCHEMA_PATH) -> None:
    """Execute the raw schema DDL idempotently."""
    ddl = schema_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(ddl)
    conn.commit()


def _normalize_value(col: str, value: Any) -> Any:
    """Convert empty CSV strings to SQL NULL and wrap nested dicts as JSONB."""
    if value is None or value == "":
        return None
    if col == "metadata":
        return Jsonb(value)
    return str(value)


def read_raw_records(spec: TableSpec, file_path: Path) -> list[dict[str, Any]]:
    """Read raw rows from a CSV or JSON file without stripping intentional text noise."""
    if spec.file_format == "csv":
        with file_path.open("r", newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))
    if spec.file_format == "json":
        with file_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, list):
            raise ValueError(f"Expected JSON array in {file_path}, got {type(data).__name__}")
        return data
    raise ValueError(f"Unsupported file format: {spec.file_format}")


def _is_already_loaded(conn: psycopg.Connection, batch_id: str, table_name: str) -> bool:
    """Check whether a (batch_id, table_name) pair previously completed successfully."""
    query = """
        SELECT 1
        FROM raw.ingestion_batches
        WHERE batch_id = %s AND table_name = %s AND status = 'success'
    """
    with conn.cursor() as cur:
        cur.execute(query, (batch_id, table_name))
        return cur.fetchone() is not None


def _upsert_audit(
    conn: psycopg.Connection,
    batch_id: str,
    table_name: str,
    source_file: str,
    row_count: int,
    status: str,
    error_message: str | None = None,
) -> None:
    """Insert or update an audit entry in raw.ingestion_batches."""
    query = """
        INSERT INTO raw.ingestion_batches (
            batch_id, table_name, source_file, row_count, status, error_message, loaded_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, NOW())
        ON CONFLICT (batch_id, table_name) DO UPDATE
        SET source_file   = EXCLUDED.source_file,
            row_count     = EXCLUDED.row_count,
            status        = EXCLUDED.status,
            error_message = EXCLUDED.error_message,
            loaded_at     = NOW()
    """
    with conn.cursor() as cur:
        cur.execute(query, (batch_id, table_name, source_file, row_count, status, error_message))


def load_table(
    conn: psycopg.Connection,
    batch_id: str,
    spec: TableSpec,
    file_path: Path,
    reload: bool = False,
) -> dict[str, Any]:
    """Load one raw file into its raw.* PostgreSQL table inside an atomic transaction."""
    source_file = str(file_path)
    if not reload and _is_already_loaded(conn, batch_id, spec.table_name):
        logger.info("[%s] raw.%s skipped (already loaded)", batch_id, spec.table_name)
        return {
            "batch_id": batch_id,
            "table_name": spec.table_name,
            "row_count": 0,
            "status": "skipped",
        }

    try:
        raw_rows = read_raw_records(spec, file_path)
        all_cols = (*spec.columns, "_batch_id", "_source_file")
        insert_sql = sql.SQL("INSERT INTO {table} ({cols}) VALUES ({vals})").format(
            table=sql.Identifier("raw", spec.table_name),
            cols=sql.SQL(", ").join(sql.Identifier(c) for c in all_cols),
            vals=sql.SQL(", ").join(sql.Placeholder() for _ in all_cols),
        )
        params = [
            (*(_normalize_value(col, row.get(col)) for col in spec.columns), batch_id, source_file)
            for row in raw_rows
        ]

        with conn.cursor() as cur:
            if reload:
                cur.execute(
                    sql.SQL("DELETE FROM {table} WHERE _batch_id = %s").format(
                        table=sql.Identifier("raw", spec.table_name)
                    ),
                    (batch_id,),
                )
            if params:
                cur.executemany(insert_sql, params)
        _upsert_audit(conn, batch_id, spec.table_name, source_file, len(params), "success")
        conn.commit()
        logger.info("[%s] raw.%s loaded (%d rows)", batch_id, spec.table_name, len(params))
        return {
            "batch_id": batch_id,
            "table_name": spec.table_name,
            "row_count": len(params),
            "status": "loaded",
        }
    except Exception as exc:
        conn.rollback()
        logger.error("[%s] raw.%s failed: %s", batch_id, spec.table_name, exc)
        _upsert_audit(conn, batch_id, spec.table_name, source_file, 0, "failed", str(exc)[:500])
        conn.commit()
        raise


def load_batch_dir(
    conn: psycopg.Connection,
    batch_dir: Path,
    reload: bool = False,
) -> list[dict[str, Any]]:
    """Load all 6 raw entity files for a single dated batch directory."""
    batch_id = batch_dir.name
    logger.info("Starting raw ingestion for batch %s (reload=%s)", batch_id, reload)
    results: list[dict[str, Any]] = []
    for spec in TABLE_SPECS:
        file_path = batch_dir / spec.filename
        if not file_path.exists():
            raise FileNotFoundError(f"Expected raw file not found: {file_path}")
        results.append(load_table(conn, batch_id, spec, file_path, reload=reload))
    return results


def discover_batch_dirs(raw_root: Path, batch_filter: str | None = None) -> list[Path]:
    """Return sorted batch directories under raw_root, optionally filtered to one batch_id."""
    if not raw_root.exists():
        raise FileNotFoundError(f"Raw data directory does not exist: {raw_root}")
    if batch_filter:
        target = raw_root / batch_filter
        if not target.is_dir():
            raise FileNotFoundError(f"Batch directory not found: {target}")
        return [target]
    dirs = sorted(p for p in raw_root.iterdir() if p.is_dir())
    if not dirs:
        raise FileNotFoundError(f"No batch directories found under {raw_root}")
    return dirs


def load_all(
    dsn: str,
    raw_root: Path = Path("data/raw"),
    batch_filter: str | None = None,
    reload: bool = False,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> list[dict[str, Any]]:
    """Initialize raw schema and load all discovered batch folders into PostgreSQL."""
    batch_dirs = discover_batch_dirs(raw_root, batch_filter=batch_filter)
    summary: list[dict[str, Any]] = []
    with psycopg.connect(dsn) as conn:
        apply_schema(conn, schema_path=schema_path)
        for batch_dir in batch_dirs:
            summary.extend(load_batch_dir(conn, batch_dir, reload=reload))
    return summary


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for loading raw batches into PostgreSQL."""
    parser = argparse.ArgumentParser(description="Load raw LedgerFlow CSV/JSON batches into PostgreSQL.")
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"), help="Root raw batch directory.")
    parser.add_argument("--batch", type=str, default=None, help="Specific batch folder name (e.g. 2026-11-24).")
    parser.add_argument("--reload", action="store_true", help="Replace already-loaded rows for matching batch_id.")
    parser.add_argument("--dsn", type=str, default=default_dsn(), help="PostgreSQL connection string.")
    return parser.parse_args()


def main() -> None:
    """Run raw ingestion and print a per-table audit summary."""
    args = parse_args()
    results = load_all(
        dsn=args.dsn,
        raw_root=args.raw_dir,
        batch_filter=args.batch,
        reload=args.reload,
    )
    for item in results:
        print(
            f"[{item['batch_id']}] raw.{item['table_name']:<14} "
            f"{item['status']:<8} ({item['row_count']} rows)"
        )


if __name__ == "__main__":
    main()
