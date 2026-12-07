"""PostgreSQL connection and dbt artifact helpers for the LedgerFlow API."""

from __future__ import annotations

import getpass
import json
import os
from collections.abc import Generator
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from shared.logger import get_logger

logger = get_logger(__name__)

DEFAULT_RUN_RESULTS_PATH = (
    Path(__file__).resolve().parent.parent / "dbt_ledgerflow" / "target" / "run_results.json"
)


def get_database_url() -> str:
    """Return DATABASE_URL from env or default to local ledgerflow Postgres."""
    return os.environ.get(
        "DATABASE_URL",
        f"postgresql://{getpass.getuser()}@localhost:5432/ledgerflow",
    )


def get_db() -> Generator[psycopg.Connection, None, None]:
    """Yield a read-ready PostgreSQL connection using dict_row."""
    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        yield conn


DEMO_BATCH_IDS = frozenset({"2026-11-24", "2026-11-25"})


def get_dataset_status(conn: psycopg.Connection) -> dict[str, str | None]:
    """Return active as_of_date and whether loaded data is synthetic demo or custom upload."""
    as_of_row = conn.execute(
        "SELECT COALESCE(MAX(as_of_date)::TEXT, (SELECT MAX(invoice_date)::TEXT FROM marts.fct_invoices)) AS as_of_date "
        "FROM marts.fct_receivables_aging"
    ).fetchone()
    as_of_date = as_of_row["as_of_date"] if as_of_row else None

    batch_rows = conn.execute(
        "SELECT DISTINCT batch_id FROM raw.ingestion_batches WHERE status = 'success'"
    ).fetchall()
    batch_ids = {row["batch_id"] for row in batch_rows}
    dataset_mode = "demo" if not batch_ids or batch_ids.issubset(DEMO_BATCH_IDS) else "custom"

    return {
        "as_of_date": as_of_date,
        "dataset_mode": dataset_mode,
    }


def read_dbt_run_results() -> dict[str, Any]:
    """Read dbt target/run_results.json safely, returning a fallback if missing or invalid."""
    fallback: dict[str, Any] = {
        "available": False,
        "dbt_command": None,
        "generated_at": None,
        "total": 0,
        "passed": 0,
        "failed": 0,
        "warned": 0,
        "skipped": 0,
        "results": [],
    }
    path = Path(os.environ.get("DBT_RUN_RESULTS_PATH", str(DEFAULT_RUN_RESULTS_PATH)))
    if not path.is_file():
        logger.warning("dbt run_results.json not found at %s; returning fallback", path)
        return fallback

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to parse dbt run_results.json at %s (%s); returning fallback", path, exc)
        return fallback

    raw_results = payload.get("results") or []
    passed = failed = warned = skipped = 0
    compact_results: list[dict[str, Any]] = []

    for item in raw_results:
        status = str(item.get("status", "unknown")).lower()
        if status in {"pass", "success"}:
            passed += 1
        elif status in {"fail", "error"}:
            failed += 1
        elif status == "warn":
            warned += 1
        elif status == "skipped":
            skipped += 1

        unique_id = str(item.get("unique_id", ""))
        parts = unique_id.split(".")
        compact_results.append(
            {
                "unique_id": unique_id,
                "resource_type": parts[0] if parts else "unknown",
                "name": parts[2] if len(parts) >= 3 else unique_id,
                "status": status,
                "execution_time": round(float(item.get("execution_time") or 0.0), 4),
            }
        )

    metadata = payload.get("metadata") or {}
    args = payload.get("args") or {}
    return {
        "available": True,
        "dbt_command": args.get("which"),
        "generated_at": metadata.get("generated_at"),
        "total": len(raw_results),
        "passed": passed,
        "failed": failed,
        "warned": warned,
        "skipped": skipped,
        "results": compact_results,
    }
