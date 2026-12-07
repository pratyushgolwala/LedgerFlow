"""FastAPI router for multi-format accounting uploads, templates, and demo reset."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import openpyxl
import psycopg
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from backend.db import get_database_url, read_dbt_run_results
from ingestion.generate_data import (
    CSV_SCHEMAS,
    generate_all,
    money_str,
    quantize_money,
    write_csv,
    write_json,
)
from ingestion.load_raw import apply_schema, load_batch_dir
from ingestion.parsers import (
    ALLOWED_UPLOAD_EXTENSIONS,
    ENTITY_FIELD_SPECS,
    MAX_UPLOAD_FILE_BYTES,
    ZipSecurityError,
    parse_uploaded_file,
)
from shared.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(tags=["upload"])

ROOT_DIR = Path(__file__).resolve().parent.parent
DBT_DIR = ROOT_DIR / "dbt_ledgerflow"

_PIPELINE_LOCK = threading.Lock()

ERP_STATUS_MAP = {
    "issued": "issued",
    "open": "issued",
    "unpaid": "issued",
    "pending": "issued",
    "partially_paid": "partially_paid",
    "partial": "partially_paid",
    "part_paid": "partially_paid",
    "paid": "paid",
    "closed": "paid",
    "settled": "paid",
    "overdue": "overdue",
    "past_due": "overdue",
    "void": "void",
    "cancelled": "void",
    "canceled": "void",
}

PAYMENT_METHOD_MAP = {
    "ach": "ach",
    "wire": "wire",
    "bank": "wire",
    "bank_transfer": "wire",
    "transfer": "wire",
    "neft": "neft",
    "upi": "neft",
    "imps": "neft",
    "rtgs": "rtgs",
    "check": "check",
    "cheque": "check",
    "cash": "check",
}

PAYMENT_STATUS_MAP = {
    "settled": "settled",
    "paid": "settled",
    "cleared": "settled",
    "success": "settled",
    "completed": "settled",
    "pending": "pending",
    "processing": "pending",
    "failed": "failed",
    "bounced": "failed",
    "reversed": "failed",
}

CREDIT_STATUS_MAP = {
    "approved": "approved",
    "issued": "approved",
    "settled": "approved",
    "pending": "pending",
    "draft": "pending",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "void": "cancelled",
}

RISK_TIER_MAP = {
    "low": "low",
    "a": "low",
    "medium": "medium",
    "med": "medium",
    "normal": "medium",
    "b": "medium",
    "high": "high",
    "c": "high",
}

REGION_MAP = {
    "north": "North",
    "south": "South",
    "west": "West",
    "east": "East",
}


class TableMappingInput(BaseModel):
    """Confirmed entity assignment and canonical->source column mapping for one table."""

    source_id: str
    target_entity: str | None = None
    column_map: dict[str, str] = {}


class UploadRunRequest(BaseModel):
    """Payload to normalize, load, and transform a previously inspected upload."""

    upload_id: str
    mappings: list[TableMappingInput]
    as_of_date: str | None = None


def _staging_root() -> Path:
    custom = os.environ.get("UPLOAD_TEMP_DIR")
    root = Path(custom) if custom else Path(tempfile.gettempdir()) / "ledgerflow_uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _cleanup_stale_uploads(root: Path, max_age_hours: int = 4) -> None:
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
    for child in root.iterdir():
        if child.is_dir():
            try:
                if child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
            except OSError:
                continue


def _resolve_dbt_exe() -> str:
    candidate = Path(sys.executable).with_name("dbt")
    if candidate.is_file():
        return str(candidate)
    return shutil.which("dbt") or "dbt"


def _dbt_env() -> dict[str, str]:
    """Ensure dbt subprocess sees PG* variables consistent with get_database_url()."""
    env = os.environ.copy()
    parsed = urlparse(get_database_url())
    if parsed.hostname:
        env.setdefault("PGHOST", parsed.hostname)
    if parsed.port:
        env.setdefault("PGPORT", str(parsed.port))
    if parsed.username:
        env.setdefault("PGUSER", unquote(parsed.username))
    if parsed.password is not None:
        env.setdefault("PGPASSWORD", unquote(parsed.password))
    db_name = parsed.path.lstrip("/")
    if db_name:
        env.setdefault("PGDATABASE", db_name)
    return env


def _run_dbt_command(args: list[str], extra_vars: dict[str, Any] | None = None) -> None:
    cmd = [_resolve_dbt_exe(), *args, "--profiles-dir", "."]
    if extra_vars:
        cmd.extend(["--vars", json.dumps(extra_vars)])
    logger.info("Executing dbt command: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd,
        cwd=str(DBT_DIR),
        env=_dbt_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tail = (proc.stdout + "\n" + proc.stderr).strip()[-1200:]
        logger.error("dbt failed (%s): %s", proc.returncode, tail)
        raise HTTPException(
            status_code=500,
            detail=f"dbt command failed ({' '.join(args)}): {tail}",
        )


def _reset_warehouse(conn: psycopg.Connection) -> None:
    """Drop snapshots/marts and truncate raw tables so datasets never mix."""
    apply_schema(conn)
    with conn.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS snapshots, marts CASCADE;")
        cur.execute(
            """
            TRUNCATE TABLE
                raw.brokers,
                raw.products,
                raw.customers,
                raw.invoices,
                raw.payments,
                raw.credit_notes,
                raw.ingestion_batches;
            """
        )
    conn.commit()


def _parse_date(value: Any, field: str, row_num: int) -> date:
    if value is None or str(value).strip() == "":
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: missing required date '{field}'.",
        )
    text = str(value).strip()
    if "T" in text:
        text = text.split("T", 1)[0]
    elif " " in text and len(text) > 10:
        text = text.split(" ", 1)[0]

    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise HTTPException(
        status_code=422,
        detail=f"Row {row_num}: invalid date '{value}' for '{field}' (expected YYYY-MM-DD).",
    )


def _parse_decimal(value: Any, field: str, row_num: int, non_negative: bool = True) -> Decimal:
    if value is None or str(value).strip() == "":
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: missing required numeric value '{field}'.",
        )
    cleaned = re.sub(r"[,$₹€\s]", "", str(value).strip())
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: invalid numeric value '{value}' for '{field}'.",
        ) from exc
    if non_negative and dec < Decimal("0"):
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: '{field}' cannot be negative ({value}).",
        )
    return quantize_money(dec)


def _parse_positive_int(value: Any, field: str, row_num: int, default: int | None = None) -> int:
    if value is None or str(value).strip() == "":
        if default is not None:
            return default
        raise HTTPException(status_code=422, detail=f"Row {row_num}: missing integer '{field}'.")
    try:
        parsed = int(Decimal(str(value).strip()))
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: invalid integer '{value}' for '{field}'.",
        ) from exc
    if parsed <= 0:
        raise HTTPException(
            status_code=422,
            detail=f"Row {row_num}: '{field}' must be positive ({value}).",
        )
    return parsed


def _parse_terms_days(value: Any) -> int:
    if value is None or str(value).strip() == "":
        return 30
    digits = re.findall(r"\d+", str(value))
    if not digits:
        return 30
    val = int(digits[0])
    if val in (30, 45, 60):
        return val
    return min((30, 45, 60), key=lambda opt: abs(opt - val))


def _normalize_enum(value: Any, mapping: dict[str, str], default: str) -> str:
    if value is None or str(value).strip() == "":
        return default
    key = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return mapping.get(key, default)


def _normalize_bool_str(value: Any, default: str = "true") -> str:
    if value is None or str(value).strip() == "":
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "active"}:
        return "true"
    if text in {"0", "false", "no", "n", "inactive"}:
        return "false"
    return default


def _clean_str(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _iso_ts_from_date(day: date, raw_ts: Any = None) -> str:
    if raw_ts is not None and str(raw_ts).strip() != "":
        text = str(raw_ts).strip()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
    return f"{day.isoformat()}T00:00:00Z"


def _sample_template_data() -> dict[str, list[dict[str, Any]]]:
    """Return consistent sample rows across all 6 entities for downloadable templates."""
    return {
        "brokers": [
            {
                "broker_id": "BRK-101",
                "broker_name": "Aarav Sharma",
                "region": "North",
                "commission_rate": "0.0350",
                "is_active": "true",
                "updated_at": "2026-10-01T09:00:00Z",
            },
            {
                "broker_id": "BRK-102",
                "broker_name": "Meera Nair",
                "region": "West",
                "commission_rate": "0.0400",
                "is_active": "true",
                "updated_at": "2026-10-01T09:00:00Z",
            },
        ],
        "products": [
            {
                "product_id": "PRD-101",
                "sku": "SKU-PKG-001",
                "product_name": "Corrugated Shipping Box 18x12",
                "category": "Industrial Packaging",
                "unit_of_measure": "box",
                "base_unit_price": "45.00",
                "is_active": "true",
                "updated_at": "2026-10-01T09:00:00Z",
            },
            {
                "product_id": "PRD-102",
                "sku": "SKU-ELC-002",
                "product_name": "Armored Copper Cable 100m",
                "category": "Electrical Supplies",
                "unit_of_measure": "coil",
                "base_unit_price": "210.00",
                "is_active": "true",
                "updated_at": "2026-10-01T09:00:00Z",
            },
        ],
        "customers": [
            {
                "customer_id": "CUST-101",
                "default_broker_id": "BRK-101",
                "customer_name": "Apex Distributors",
                "city": "Mumbai",
                "segment": "Logistics",
                "payment_terms_days": 30,
                "credit_limit": "50000.00",
                "risk_tier": "low",
                "updated_at": "2026-10-01T09:00:00Z",
            },
            {
                "customer_id": "CUST-102",
                "default_broker_id": "BRK-102",
                "customer_name": "Bharat Supply Co",
                "city": "Pune",
                "segment": "Construction",
                "payment_terms_days": 45,
                "credit_limit": "30000.00",
                "risk_tier": "high",
                "updated_at": "2026-10-01T09:00:00Z",
            },
        ],
        "invoices": [
            {
                "invoice_id": "INV-1001",
                "customer_id": "CUST-101",
                "broker_id": "BRK-101",
                "product_id": "PRD-101",
                "invoice_date": "2026-10-05",
                "due_date": "2026-11-04",
                "quantity": 100,
                "unit_price": "45.00",
                "invoice_amount": "4500.00",
                "status": "paid",
                "updated_at": "2026-10-25T12:00:00Z",
            },
            {
                "invoice_id": "INV-1002",
                "customer_id": "CUST-102",
                "broker_id": "BRK-102",
                "product_id": "PRD-102",
                "invoice_date": "2026-10-10",
                "due_date": "2026-11-24",
                "quantity": 40,
                "unit_price": "210.00",
                "invoice_amount": "8400.00",
                "status": "partially_paid",
                "updated_at": "2026-11-15T14:00:00Z",
            },
            {
                "invoice_id": "INV-1003",
                "customer_id": "CUST-102",
                "broker_id": "",
                "product_id": "PRD-101",
                "invoice_date": "2026-09-15",
                "due_date": "2026-10-30",
                "quantity": 60,
                "unit_price": "45.00",
                "invoice_amount": "2700.00",
                "status": "overdue",
                "updated_at": "2026-09-15T10:00:00Z",
            },
        ],
        "payments": [
            {
                "payment_id": "PAY-1001",
                "invoice_id": "INV-1001",
                "customer_id": "CUST-101",
                "payment_date": "2026-10-25",
                "amount_paid": "4500.00",
                "payment_method": "neft",
                "payment_status": "settled",
                "metadata": {"bank_ref": "UTR10002001", "currency": "USD", "source_channel": "template"},
                "updated_at": "2026-10-25T12:00:00Z",
            },
            {
                "payment_id": "PAY-1002",
                "invoice_id": "INV-1002",
                "customer_id": "CUST-102",
                "payment_date": "2026-11-15",
                "amount_paid": "4000.00",
                "payment_method": "wire",
                "payment_status": "settled",
                "metadata": {"bank_ref": "UTR10002002", "currency": "USD", "source_channel": "template"},
                "updated_at": "2026-11-15T14:00:00Z",
            },
        ],
        "credit_notes": [
            {
                "credit_note_id": "CN-1001",
                "invoice_id": "INV-1002",
                "customer_id": "CUST-102",
                "credit_date": "2026-11-12",
                "credit_amount": "400.00",
                "reason": "damaged_goods",
                "status": "approved",
                "updated_at": "2026-11-12T11:00:00Z",
            }
        ],
    }


@router.get("/api/upload/template")
def download_upload_template(
    format: str = Query(default="xlsx", pattern="^(xlsx|zip)$"),
) -> Response:
    """Download a pre-populated multi-sheet .xlsx or .zip accounting template."""
    data = _sample_template_data()
    buf = io.BytesIO()

    if format == "xlsx":
        wb = openpyxl.Workbook()
        first = True
        for entity, rows in data.items():
            ws = wb.active if first else wb.create_sheet(title=entity)
            ws.title = entity
            first = False
            if entity == "payments":
                headers = [
                    "payment_id", "invoice_id", "customer_id", "payment_date",
                    "amount_paid", "payment_method", "payment_status", "bank_ref", "updated_at",
                ]
                ws.append(headers)
                for r in rows:
                    ws.append([
                        r["payment_id"], r["invoice_id"], r["customer_id"], r["payment_date"],
                        r["amount_paid"], r["payment_method"], r["payment_status"],
                        (r.get("metadata") or {}).get("bank_ref", ""), r["updated_at"],
                    ])
            else:
                headers = CSV_SCHEMAS.get(entity) or list(rows[0].keys())
                ws.append(headers)
                for r in rows:
                    ws.append([r.get(h, "") for h in headers])
        wb.save(buf)
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="ledgerflow_template.xlsx"'},
        )

    import csv as std_csv

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for entity in ("brokers", "products", "customers", "invoices"):
            s_buf = io.StringIO()
            headers = CSV_SCHEMAS[entity]
            writer = std_csv.DictWriter(s_buf, fieldnames=headers)
            writer.writeheader()
            writer.writerows(data[entity])
            zf.writestr(f"{entity}.csv", s_buf.getvalue())
        zf.writestr("payments.json", json.dumps(data["payments"], indent=2))
        zf.writestr("credit_notes.json", json.dumps(data["credit_notes"], indent=2))

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="ledgerflow_template.zip"'},
    )


@router.post("/api/upload/inspect")
async def inspect_upload(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Stage uploaded files safely, parse sheets/tables, and return auto-suggested mappings."""
    if not files:
        raise HTTPException(status_code=400, detail="Upload at least one accounting file.")

    root = _staging_root()
    _cleanup_stale_uploads(root)
    upload_id = uuid.uuid4().hex[:12]
    session_dir = root / upload_id
    session_dir.mkdir(parents=True, exist_ok=True)

    parsed_tables = []
    files_received: list[str] = []

    try:
        for upload in files:
            safe_name = Path(upload.filename or "upload").name
            if not safe_name or safe_name.startswith("."):
                raise HTTPException(status_code=400, detail="Invalid uploaded filename.")
            ext = Path(safe_name).suffix.lower()
            if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_UPLOAD_EXTENSIONS)}",
                )

            raw_bytes = await upload.read()
            if len(raw_bytes) > MAX_UPLOAD_FILE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"File '{safe_name}' exceeds 25 MB upload limit.",
                )

            dest = session_dir / safe_name
            dest.write_bytes(raw_bytes)
            files_received.append(safe_name)

            tables = parse_uploaded_file(
                dest,
                source_name=safe_name,
                extract_root=session_dir / f"unzipped_{uuid.uuid4().hex[:6]}",
            )
            parsed_tables.extend(tables)
    except HTTPException:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise
    except (ZipSecurityError, ValueError, zipfile.BadZipFile) as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        logger.exception("Unexpected error parsing upload %s", upload_id)
        raise HTTPException(status_code=400, detail=f"Failed to parse uploaded file: {exc}") from exc

    if not parsed_tables:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise HTTPException(
            status_code=422,
            detail="No non-empty tables or sheets were found in the uploaded file(s).",
        )

    # Deduplicate source_id if identical filenames were uploaded together
    seen_ids: set[str] = set()
    serialized_tables: list[dict[str, Any]] = []
    for idx, tbl in enumerate(parsed_tables, start=1):
        sid = tbl.source_id
        if sid in seen_ids:
            sid = f"{sid}#{idx}"
        seen_ids.add(sid)
        serialized_tables.append(
            {
                "source_id": sid,
                "source_name": tbl.source_name,
                "section_name": tbl.section_name,
                "row_count": len(tbl.rows),
                "headers": tbl.headers,
                "suggested_entity": tbl.suggested_entity,
                "suggested_mappings": tbl.suggested_mappings,
                "preview_rows": tbl.preview_rows,
                "rows": tbl.rows,
            }
        )

    (session_dir / "parsed_tables.json").write_text(
        json.dumps(serialized_tables),
        encoding="utf-8",
    )

    return {
        "upload_id": upload_id,
        "files_received": files_received,
        "tables": [
            {k: v for k, v in tbl.items() if k != "rows"}
            for tbl in serialized_tables
        ],
        "entity_specs": ENTITY_FIELD_SPECS,
    }


def _extract_mapped_rows(
    raw_rows: list[dict[str, Any]],
    column_map: dict[str, str],
) -> list[dict[str, Any]]:
    return [
        {
            canonical: row.get(source_col)
            for canonical, source_col in column_map.items()
            if source_col
        }
        for row in raw_rows
    ]


def _normalize_and_build_batch(
    tables_by_id: dict[str, dict[str, Any]],
    mappings: list[TableMappingInput],
    batch_dir: Path,
    requested_as_of_date: str | None,
) -> tuple[dict[str, int], str]:
    """Validate mappings, synthesize missing master dimensions, and write 6 raw batch files."""
    by_entity: dict[str, list[dict[str, Any]]] = {k: [] for k in ENTITY_FIELD_SPECS}

    for item in mappings:
        if not item.target_entity or item.target_entity == "ignore":
            continue
        if item.target_entity not in ENTITY_FIELD_SPECS:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown target entity '{item.target_entity}'.",
            )
        source_tbl = tables_by_id.get(item.source_id)
        if source_tbl is None:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown source_id '{item.source_id}'.",
            )
        by_entity[item.target_entity].extend(
            _extract_mapped_rows(source_tbl["rows"], item.column_map)
        )

    if not by_entity["invoices"]:
        raise HTTPException(
            status_code=422,
            detail="At least one non-empty table must be mapped to 'invoices'.",
        )

    all_dates: list[date] = []

    # 1. Brokers (explicitly mapped)
    brokers_by_id: dict[str, dict[str, Any]] = {}
    broker_name_to_id: dict[str, str] = {}
    for idx, row in enumerate(by_entity["brokers"], start=1):
        b_name = _clean_str(row.get("broker_name"))
        b_id = _clean_str(row.get("broker_id")) or (f"BRK-{idx:03d}" if b_name else "")
        if not b_id:
            raise HTTPException(status_code=422, detail=f"Brokers row {idx}: missing broker_id/broker_name.")
        if not b_name:
            b_name = f"Broker {b_id}"
        rate = _parse_decimal(row.get("commission_rate", "0.0300"), "commission_rate", idx)
        if rate > Decimal("1.00"):
            rate = (rate / Decimal("100")).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        else:
            rate = rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        upd_date = _parse_date(row.get("updated_at"), "updated_at", idx) if _clean_str(row.get("updated_at")) else date.today()
        brokers_by_id[b_id] = {
            "broker_id": b_id,
            "broker_name": b_name,
            "region": REGION_MAP.get(_clean_str(row.get("region")).lower(), "North"),
            "commission_rate": f"{rate:.4f}",
            "is_active": _normalize_bool_str(row.get("is_active"), "true"),
            "updated_at": _iso_ts_from_date(upd_date, row.get("updated_at")),
        }
        broker_name_to_id[b_name.lower()] = b_id

    def _ensure_broker(raw_id: Any, raw_name: Any) -> str | None:
        b_id = _clean_str(raw_id)
        b_name = _clean_str(raw_name)
        if not b_id and not b_name:
            return None
        if not b_id:
            b_id = broker_name_to_id.get(b_name.lower()) or f"BRK-{len(brokers_by_id) + 1:03d}"
        if b_id not in brokers_by_id:
            resolved_name = b_name or f"Broker {b_id}"
            brokers_by_id[b_id] = {
                "broker_id": b_id,
                "broker_name": resolved_name,
                "region": "North",
                "commission_rate": "0.0300",
                "is_active": "true",
                "updated_at": "2026-01-01T00:00:00Z",
            }
            broker_name_to_id[resolved_name.lower()] = b_id
        return b_id

    # 2. Products (explicitly mapped)
    products_by_id: dict[str, dict[str, Any]] = {}
    product_key_to_id: dict[str, str] = {}
    for idx, row in enumerate(by_entity["products"], start=1):
        p_name = _clean_str(row.get("product_name"))
        sku = _clean_str(row.get("sku"))
        p_id = _clean_str(row.get("product_id")) or (f"PRD-{idx:03d}" if (p_name or sku) else "")
        if not p_id:
            raise HTTPException(status_code=422, detail=f"Products row {idx}: missing product_id/product_name.")
        resolved_name = p_name or sku or f"Product {p_id}"
        resolved_sku = sku or f"SKU-{p_id}"
        base_price = (
            _parse_decimal(row.get("base_unit_price"), "base_unit_price", idx)
            if _clean_str(row.get("base_unit_price"))
            else Decimal("0.00")
        )
        upd_date = _parse_date(row.get("updated_at"), "updated_at", idx) if _clean_str(row.get("updated_at")) else date.today()
        products_by_id[p_id] = {
            "product_id": p_id,
            "sku": resolved_sku.upper(),
            "product_name": resolved_name,
            "category": _clean_str(row.get("category")) or "Wholesale Goods",
            "unit_of_measure": (_clean_str(row.get("unit_of_measure")) or "unit").lower(),
            "base_unit_price": money_str(base_price),
            "is_active": _normalize_bool_str(row.get("is_active"), "true"),
            "updated_at": _iso_ts_from_date(upd_date, row.get("updated_at")),
        }
        product_key_to_id[resolved_sku.lower()] = p_id
        product_key_to_id[resolved_name.lower()] = p_id

    def _ensure_product(raw_id: Any, raw_sku: Any, raw_name: Any, fallback_price: Decimal) -> str:
        p_id = _clean_str(raw_id)
        sku = _clean_str(raw_sku)
        p_name = _clean_str(raw_name)
        lookup_key = (sku or p_name).lower()
        if not p_id and lookup_key:
            p_id = product_key_to_id.get(lookup_key, "")
        if not p_id:
            if not sku and not p_name:
                p_id = "PRD-DEFAULT"
            else:
                p_id = f"PRD-{len(products_by_id) + 1:03d}"
        if p_id not in products_by_id:
            resolved_name = p_name or sku or "Wholesale Order Item"
            resolved_sku = (sku or f"SKU-{p_id}").upper()
            products_by_id[p_id] = {
                "product_id": p_id,
                "sku": resolved_sku,
                "product_name": resolved_name,
                "category": "Wholesale Goods",
                "unit_of_measure": "unit",
                "base_unit_price": money_str(fallback_price),
                "is_active": "true",
                "updated_at": "2026-01-01T00:00:00Z",
            }
            product_key_to_id[resolved_sku.lower()] = p_id
            product_key_to_id[resolved_name.lower()] = p_id
        return p_id

    # 3. Customers (explicitly mapped)
    customers_by_id: dict[str, dict[str, Any]] = {}
    customer_name_to_id: dict[str, str] = {}
    for idx, row in enumerate(by_entity["customers"], start=1):
        c_name = _clean_str(row.get("customer_name"))
        c_id = _clean_str(row.get("customer_id")) or (f"CUST-{idx:04d}" if c_name else "")
        if not c_id:
            raise HTTPException(status_code=422, detail=f"Customers row {idx}: missing customer_id/customer_name.")
        resolved_name = c_name or f"Account {c_id}"
        default_broker = _ensure_broker(row.get("default_broker_id"), None)
        credit_limit = (
            _parse_decimal(row.get("credit_limit"), "credit_limit", idx)
            if _clean_str(row.get("credit_limit"))
            else Decimal("100000.00")
        )
        upd_date = _parse_date(row.get("updated_at"), "updated_at", idx) if _clean_str(row.get("updated_at")) else date.today()
        customers_by_id[c_id] = {
            "customer_id": c_id,
            "default_broker_id": default_broker,
            "customer_name": resolved_name,
            "city": _clean_str(row.get("city")) or None,
            "segment": _clean_str(row.get("segment")) or "Wholesale",
            "payment_terms_days": _parse_terms_days(row.get("payment_terms_days")),
            "credit_limit": money_str(credit_limit),
            "risk_tier": _normalize_enum(row.get("risk_tier"), RISK_TIER_MAP, "medium"),
            "updated_at": _iso_ts_from_date(upd_date, row.get("updated_at")),
        }
        customer_name_to_id[resolved_name.lower()] = c_id

    def _ensure_customer(raw_id: Any, raw_name: Any, broker_id: str | None) -> tuple[str, int]:
        c_id = _clean_str(raw_id)
        c_name = _clean_str(raw_name)
        if not c_id and not c_name:
            raise HTTPException(
                status_code=422,
                detail="Every invoice row must include customer_id or customer_name.",
            )
        if not c_id:
            c_id = customer_name_to_id.get(c_name.lower()) or f"CUST-{len(customers_by_id) + 1:04d}"
        if c_id not in customers_by_id:
            resolved_name = c_name or f"Account {c_id}"
            customers_by_id[c_id] = {
                "customer_id": c_id,
                "default_broker_id": broker_id,
                "customer_name": resolved_name,
                "city": None,
                "segment": "Wholesale",
                "payment_terms_days": 30,
                "credit_limit": "100000.00",
                "risk_tier": "medium",
                "updated_at": "2026-01-01T00:00:00Z",
            }
            customer_name_to_id[resolved_name.lower()] = c_id
        return c_id, int(customers_by_id[c_id]["payment_terms_days"])

    # 4. Invoices
    normalized_invoices: list[dict[str, Any]] = []
    invoices_by_id: dict[str, dict[str, Any]] = {}
    invoice_amounts: dict[str, Decimal] = {}

    for idx, row in enumerate(by_entity["invoices"], start=1):
        inv_id = _clean_str(row.get("invoice_id"))
        if not inv_id:
            raise HTTPException(status_code=422, detail=f"Invoices row {idx}: missing invoice_id.")
        inv_date = _parse_date(row.get("invoice_date"), "invoice_date", idx)
        all_dates.append(inv_date)

        broker_id = _ensure_broker(row.get("broker_id"), row.get("broker_name"))
        customer_id, customer_terms = _ensure_customer(
            row.get("customer_id"), row.get("customer_name"), broker_id
        )

        due_date = (
            _parse_date(row.get("due_date"), "due_date", idx)
            if _clean_str(row.get("due_date"))
            else inv_date + timedelta(days=customer_terms)
        )

        has_qty = _clean_str(row.get("quantity")) != ""
        has_unit_price = _clean_str(row.get("unit_price")) != ""
        has_total = _clean_str(row.get("invoice_amount")) != ""

        if has_qty and has_unit_price:
            qty = _parse_positive_int(row.get("quantity"), "quantity", idx)
            unit_price = _parse_decimal(row.get("unit_price"), "unit_price", idx)
            inv_amount = (
                _parse_decimal(row.get("invoice_amount"), "invoice_amount", idx)
                if has_total
                else quantize_money(Decimal(qty) * unit_price)
            )
            if quantize_money(Decimal(qty) * unit_price) != inv_amount:
                # Recompute consistent unit_price when uploaded invoice_amount differs from raw qty*rate
                unit_price = quantize_money(inv_amount / Decimal(qty))
                if quantize_money(Decimal(qty) * unit_price) != inv_amount:
                    qty = 1
                    unit_price = inv_amount
        elif has_total:
            inv_amount = _parse_decimal(row.get("invoice_amount"), "invoice_amount", idx)
            qty = 1
            unit_price = inv_amount
        else:
            raise HTTPException(
                status_code=422,
                detail=f"Invoices row {idx} ({inv_id}): map invoice_amount or quantity + unit_price.",
            )

        product_id = _ensure_product(
            row.get("product_id"),
            row.get("sku"),
            row.get("product_name"),
            unit_price,
        )
        erp_status = _normalize_enum(row.get("status"), ERP_STATUS_MAP, "issued")
        inv_record = {
            "invoice_id": inv_id,
            "customer_id": customer_id,
            "broker_id": broker_id,
            "product_id": product_id,
            "invoice_date": inv_date.isoformat(),
            "due_date": due_date.isoformat(),
            "quantity": qty,
            "unit_price": money_str(unit_price),
            "invoice_amount": money_str(inv_amount),
            "status": erp_status,
            "updated_at": _iso_ts_from_date(inv_date, row.get("updated_at")),
        }
        normalized_invoices.append(inv_record)
        invoices_by_id[inv_id] = inv_record
        invoice_amounts[inv_id] = inv_amount

    # 5. Payments
    normalized_payments: list[dict[str, Any]] = []
    settled_by_inv: dict[str, Decimal] = {}
    for idx, row in enumerate(by_entity["payments"], start=1):
        pay_id = _clean_str(row.get("payment_id"))
        inv_id = _clean_str(row.get("invoice_id"))
        if not pay_id or not inv_id:
            raise HTTPException(status_code=422, detail=f"Payments row {idx}: missing payment_id or invoice_id.")
        if inv_id not in invoices_by_id:
            raise HTTPException(
                status_code=422,
                detail=f"Payments row {idx} ({pay_id}): references unknown invoice_id '{inv_id}'.",
            )
        pay_date = _parse_date(row.get("payment_date"), "payment_date", idx)
        all_dates.append(pay_date)
        amount_paid = _parse_decimal(row.get("amount_paid"), "amount_paid", idx)
        pay_status = _normalize_enum(row.get("payment_status"), PAYMENT_STATUS_MAP, "settled")
        pay_method = _normalize_enum(row.get("payment_method"), PAYMENT_METHOD_MAP, "wire")

        inv_customer = invoices_by_id[inv_id]["customer_id"]
        cust_id = _clean_str(row.get("customer_id")) or inv_customer
        if cust_id not in customers_by_id:
            cust_id = inv_customer

        if pay_status == "settled":
            settled_by_inv[inv_id] = settled_by_inv.get(inv_id, Decimal("0.00")) + amount_paid

        raw_meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        bank_ref = _clean_str(row.get("bank_ref")) or raw_meta.get("bank_ref") or None
        currency = (_clean_str(row.get("currency")) or raw_meta.get("currency") or "USD").upper()
        source_channel = (_clean_str(row.get("source_channel")) or raw_meta.get("source_channel") or "custom_upload").lower()

        normalized_payments.append(
            {
                "payment_id": pay_id,
                "invoice_id": inv_id,
                "customer_id": cust_id,
                "payment_date": pay_date.isoformat(),
                "amount_paid": money_str(amount_paid),
                "payment_method": pay_method,
                "payment_status": pay_status,
                "metadata": {
                    "bank_ref": bank_ref,
                    "currency": currency,
                    "source_channel": source_channel,
                },
                "updated_at": _iso_ts_from_date(pay_date, row.get("updated_at")),
            }
        )

    # 6. Credit Notes
    normalized_credits: list[dict[str, Any]] = []
    credited_by_inv: dict[str, Decimal] = {}
    for idx, row in enumerate(by_entity["credit_notes"], start=1):
        cn_id = _clean_str(row.get("credit_note_id"))
        inv_id = _clean_str(row.get("invoice_id"))
        if not cn_id or not inv_id:
            raise HTTPException(status_code=422, detail=f"Credit notes row {idx}: missing credit_note_id or invoice_id.")
        if inv_id not in invoices_by_id:
            raise HTTPException(
                status_code=422,
                detail=f"Credit notes row {idx} ({cn_id}): references unknown invoice_id '{inv_id}'.",
            )
        cn_date = _parse_date(row.get("credit_date"), "credit_date", idx)
        all_dates.append(cn_date)
        cn_amount = _parse_decimal(row.get("credit_amount"), "credit_amount", idx)
        cn_status = _normalize_enum(row.get("status"), CREDIT_STATUS_MAP, "approved")
        inv_customer = invoices_by_id[inv_id]["customer_id"]
        cust_id = _clean_str(row.get("customer_id")) or inv_customer
        if cust_id not in customers_by_id:
            cust_id = inv_customer

        if cn_status == "approved":
            credited_by_inv[inv_id] = credited_by_inv.get(inv_id, Decimal("0.00")) + cn_amount

        normalized_credits.append(
            {
                "credit_note_id": cn_id,
                "invoice_id": inv_id,
                "customer_id": cust_id,
                "credit_date": cn_date.isoformat(),
                "credit_amount": money_str(cn_amount),
                "reason": (_clean_str(row.get("reason")) or "adjustment").lower().replace(" ", "_"),
                "status": cn_status,
                "updated_at": _iso_ts_from_date(cn_date, row.get("updated_at")),
            }
        )

    # Validate accounting balance invariants before modifying database
    for inv_id, inv in invoices_by_id.items():
        settled = settled_by_inv.get(inv_id, Decimal("0.00"))
        credited = credited_by_inv.get(inv_id, Decimal("0.00"))
        if inv["status"] == "void" and (settled > 0 or credited > 0):
            raise HTTPException(
                status_code=422,
                detail=f"Void invoice '{inv_id}' cannot have settled payments or approved credit notes.",
            )
        if settled + credited > invoice_amounts[inv_id]:
            raise HTTPException(
                status_code=422,
                detail=f"Invoice '{inv_id}' has payments + credits ({settled + credited}) exceeding invoice amount ({invoice_amounts[inv_id]}).",
            )

    if requested_as_of_date:
        resolved_as_of = _parse_date(requested_as_of_date, "as_of_date", 0).isoformat()
    else:
        resolved_as_of = max(all_dates).isoformat()

    batch_dir.mkdir(parents=True, exist_ok=True)
    brokers_rows = list(brokers_by_id.values())
    products_rows = list(products_by_id.values())
    customers_rows = list(customers_by_id.values())

    write_csv(batch_dir / "brokers.csv", CSV_SCHEMAS["brokers"], brokers_rows)
    write_csv(batch_dir / "products.csv", CSV_SCHEMAS["products"], products_rows)
    write_csv(batch_dir / "customers.csv", CSV_SCHEMAS["customers"], customers_rows)
    write_csv(batch_dir / "invoices.csv", CSV_SCHEMAS["invoices"], normalized_invoices)
    write_json(batch_dir / "payments.json", normalized_payments)
    write_json(batch_dir / "credit_notes.json", normalized_credits)

    counts = {
        "brokers": len(brokers_rows),
        "products": len(products_rows),
        "customers": len(customers_rows),
        "invoices": len(normalized_invoices),
        "payments": len(normalized_payments),
        "credit_notes": len(normalized_credits),
    }
    return counts, resolved_as_of


@router.post("/api/upload/run")
def run_uploaded_pipeline(payload: UploadRunRequest) -> dict[str, Any]:
    """Normalize uploaded data, reset warehouse, load custom batch, and execute dbt."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{4,40}", payload.upload_id):
        raise HTTPException(status_code=400, detail="Invalid upload_id.")

    session_dir = _staging_root() / payload.upload_id
    parsed_file = session_dir / "parsed_tables.json"
    if not parsed_file.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Upload session '{payload.upload_id}' not found or expired.",
        )

    raw_tables = json.loads(parsed_file.read_text(encoding="utf-8"))
    tables_by_id = {tbl["source_id"]: tbl for tbl in raw_tables}

    batch_id = f"custom-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    batch_dir = session_dir / batch_id
    row_counts, resolved_as_of = _normalize_and_build_batch(
        tables_by_id=tables_by_id,
        mappings=payload.mappings,
        batch_dir=batch_dir,
        requested_as_of_date=payload.as_of_date,
    )

    if not _PIPELINE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another pipeline run or reset is currently in progress. Please retry shortly.",
        )

    try:
        logger.info("Loading custom upload batch %s (as_of_date=%s)", batch_id, resolved_as_of)
        with psycopg.connect(get_database_url()) as conn:
            _reset_warehouse(conn)
            load_batch_dir(conn, batch_dir)

        _run_dbt_command(["snapshot"])
        _run_dbt_command(["run", "--full-refresh"], extra_vars={"as_of_date": resolved_as_of})
        _run_dbt_command(["test"], extra_vars={"as_of_date": resolved_as_of})

        dbt_summary = read_dbt_run_results()
        shutil.rmtree(session_dir, ignore_errors=True)
        return {
            "status": "ok",
            "dataset_mode": "custom",
            "batch_id": batch_id,
            "as_of_date": resolved_as_of,
            "row_counts": row_counts,
            "dbt_passed": dbt_summary["passed"],
            "dbt_total": dbt_summary["total"],
        }
    finally:
        _PIPELINE_LOCK.release()


@router.post("/api/pipeline/reset")
def reset_to_demo_dataset() -> dict[str, Any]:
    """Reset warehouse and replay the 2-batch synthetic demo dataset."""
    if not _PIPELINE_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another pipeline run or reset is currently in progress. Please retry shortly.",
        )

    try:
        raw_root = ROOT_DIR / "data" / "raw"
        demo_as_of = date(2026, 11, 25)
        batch_1_id = (demo_as_of - timedelta(days=1)).isoformat()
        batch_2_id = demo_as_of.isoformat()

        logger.info("Resetting warehouse to 2-batch synthetic demo dataset")
        generate_all(output_root=raw_root, seed=42, as_of=demo_as_of)

        with psycopg.connect(get_database_url()) as conn:
            _reset_warehouse(conn)
            load_batch_dir(conn, raw_root / batch_1_id)

        _run_dbt_command(["snapshot"])

        with psycopg.connect(get_database_url()) as conn:
            load_batch_dir(conn, raw_root / batch_2_id)

        _run_dbt_command(["snapshot"])
        _run_dbt_command(["run", "--full-refresh"])
        _run_dbt_command(["test"])

        dbt_summary = read_dbt_run_results()
        return {
            "status": "ok",
            "dataset_mode": "demo",
            "as_of_date": batch_2_id,
            "batches": [batch_1_id, batch_2_id],
            "dbt_passed": dbt_summary["passed"],
            "dbt_total": dbt_summary["total"],
        }
    finally:
        _PIPELINE_LOCK.release()
