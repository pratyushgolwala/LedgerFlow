"""Multi-format accounting file parsers, ZIP security guards, and column alias auto-mapper."""

from __future__ import annotations

import csv
import json
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import Any

import openpyxl
from dbfread import DBF

MAX_UPLOAD_FILE_BYTES = 25 * 1024 * 1024
MAX_ZIP_ENTRIES = 100
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

ALLOWED_DATA_EXTENSIONS = frozenset({".csv", ".json", ".xlsx", ".dbf", ".xml"})
ALLOWED_UPLOAD_EXTENSIONS = ALLOWED_DATA_EXTENSIONS | frozenset({".zip"})

ENTITY_FIELD_SPECS: dict[str, dict[str, list[str]]] = {
    "invoices": {
        "required": ["invoice_id", "invoice_date", "invoice_amount"],
        "optional": [
            "customer_id",
            "customer_name",
            "broker_id",
            "broker_name",
            "product_id",
            "sku",
            "product_name",
            "due_date",
            "quantity",
            "unit_price",
            "status",
            "updated_at",
        ],
    },
    "customers": {
        "required": ["customer_name"],
        "optional": [
            "customer_id",
            "default_broker_id",
            "city",
            "segment",
            "payment_terms_days",
            "credit_limit",
            "risk_tier",
            "updated_at",
        ],
    },
    "brokers": {
        "required": ["broker_name"],
        "optional": [
            "broker_id",
            "region",
            "commission_rate",
            "is_active",
            "updated_at",
        ],
    },
    "products": {
        "required": ["product_name"],
        "optional": [
            "product_id",
            "sku",
            "category",
            "unit_of_measure",
            "base_unit_price",
            "is_active",
            "updated_at",
        ],
    },
    "payments": {
        "required": ["payment_id", "invoice_id", "payment_date", "amount_paid"],
        "optional": [
            "customer_id",
            "payment_method",
            "payment_status",
            "bank_ref",
            "currency",
            "source_channel",
            "updated_at",
        ],
    },
    "credit_notes": {
        "required": ["credit_note_id", "invoice_id", "credit_date", "credit_amount"],
        "optional": [
            "customer_id",
            "reason",
            "status",
            "updated_at",
        ],
    },
}

ENTITY_NAME_HINTS: dict[str, tuple[str, ...]] = {
    "invoices": ("invoice", "invoices", "bill", "bills", "sales", "voucher", "vouchers", "receivable"),
    "customers": ("customer", "customers", "party", "parties", "buyer", "buyers", "debtor", "debtors", "client"),
    "brokers": ("broker", "brokers", "agent", "agents", "salesperson", "rep"),
    "products": ("product", "products", "item", "items", "sku", "skus", "catalog"),
    "payments": ("payment", "payments", "receipt", "receipts", "collection", "collections", "settlement"),
    "credit_notes": ("credit_note", "credit_notes", "creditnote", "credit", "credits", "return", "returns"),
}

COMMON_ALIASES: dict[str, tuple[str, ...]] = {
    "customer_id": ("customer_id", "cust_id", "party_id", "party_code", "buyer_id", "buyer_code", "account_id"),
    "customer_name": ("customer_name", "party_name", "buyer_name", "buyer", "client_name", "account_name", "customer", "debtor_name", "company_name"),
    "default_broker_id": ("default_broker_id", "assigned_broker_id"),
    "city": ("city", "town", "location"),
    "segment": ("segment", "industry", "vertical", "customer_type"),
    "payment_terms_days": ("payment_terms_days", "payment_terms", "terms_days", "credit_days", "net_days", "terms"),
    "credit_limit": ("credit_limit", "max_credit", "credit_cap", "limit"),
    "risk_tier": ("risk_tier", "risk_rating", "risk_category", "credit_rating", "risk"),
    "broker_id": ("broker_id", "agent_id", "agent_code", "salesperson_id", "rep_id"),
    "broker_name": ("broker_name", "agent_name", "salesperson", "sales_rep", "broker", "agent"),
    "region": ("region", "territory", "zone"),
    "commission_rate": ("commission_rate", "comm_rate", "commission_pct", "commission"),
    "is_active": ("is_active", "active", "enabled"),
    "product_id": ("product_id", "prod_id", "item_id", "item_code"),
    "sku": ("sku", "stock_code", "item_sku", "part_no", "part_number", "material_code"),
    "product_name": ("product_name", "item_name", "item_description", "description", "product"),
    "category": ("category", "product_category", "item_group"),
    "unit_of_measure": ("unit_of_measure", "uom", "unit"),
    "base_unit_price": ("base_unit_price", "list_price", "mrp", "standard_price"),
    "invoice_id": ("invoice_id", "inv_id", "inv_no", "invoice_no", "invoice_number", "bill_no", "bill_number", "voucher_no", "doc_no"),
    "invoice_date": ("invoice_date", "inv_date", "bill_date", "doc_date", "voucher_date", "issued_date"),
    "due_date": ("due_date", "payment_due_date", "maturity_date", "due_on"),
    "quantity": ("quantity", "qty", "units", "pcs", "order_qty"),
    "unit_price": ("unit_price", "item_rate", "unit_rate", "selling_price", "rate", "price"),
    "invoice_amount": ("invoice_amount", "inv_amount", "grand_total", "total_amount", "bill_amount", "net_amount", "total"),
    "payment_id": ("payment_id", "pay_id", "payment_no", "receipt_id", "receipt_no", "txn_id", "transaction_id"),
    "payment_date": ("payment_date", "pay_date", "receipt_date", "paid_on", "paid_date", "settlement_date", "txn_date"),
    "amount_paid": ("amount_paid", "paid_amount", "received_amount", "receipt_amount", "collected_amount", "payment_amount"),
    "payment_method": ("payment_method", "pay_mode", "payment_mode", "mode", "channel"),
    "payment_status": ("payment_status", "txn_status", "receipt_status", "clear_status"),
    "bank_ref": ("bank_ref", "utr", "utr_no", "reference_no", "bank_reference", "cheque_no", "ref_no"),
    "currency": ("currency", "curr", "ccy"),
    "source_channel": ("source_channel", "feed_source", "source"),
    "credit_note_id": ("credit_note_id", "cn_id", "cn_no", "credit_no", "return_id"),
    "credit_date": ("credit_date", "cn_date", "return_date", "adjustment_date"),
    "credit_amount": ("credit_amount", "cn_amount", "return_amount", "adjustment_amount"),
    "reason": ("reason", "credit_reason", "return_reason"),
    "status": ("status", "erp_status", "doc_status", "state"),
    "updated_at": ("updated_at", "last_updated", "modified_at"),
}

ENTITY_SPECIFIC_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "invoices": {
        "invoice_date": ("date", "bill_dt"),
        "invoice_amount": ("amount", "bill_total"),
        "status": ("invoice_status",),
    },
    "payments": {
        "payment_date": ("date", "txn_dt"),
        "amount_paid": ("amount",),
        "payment_status": ("status",),
    },
    "credit_notes": {
        "credit_date": ("date",),
        "credit_amount": ("amount",),
    },
    "products": {
        "base_unit_price": ("rate", "price"),
    },
}


class ZipSecurityError(ValueError):
    """Raised when an uploaded ZIP archive fails security validation."""


@dataclass
class ParsedTable:
    """Normalized representation of one parsed file, Excel sheet, or XML/JSON section."""

    source_id: str
    source_name: str
    section_name: str
    headers: list[str]
    rows: list[dict[str, Any]]
    suggested_entity: str | None
    suggested_mappings: dict[str, str]
    preview_rows: list[dict[str, Any]]


def _normalize_header(header: str) -> str:
    split_acronyms = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", header.strip())
    split_camel = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", split_acronyms)
    return re.sub(r"[^a-z0-9]+", "_", split_camel.lower()).strip("_")


def _serialize_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return value
    return str(value)


def _aliases_for(entity: str, field: str) -> tuple[str, ...]:
    specific = ENTITY_SPECIFIC_ALIASES.get(entity, {}).get(field, ())
    common = COMMON_ALIASES.get(field, (field,))
    return (*specific, *common)


def _suggest_mappings_for_entity(headers: list[str], entity: str) -> dict[str, str]:
    normalized_lookup: dict[str, str] = {}
    for raw_header in headers:
        norm = _normalize_header(raw_header)
        if norm and norm not in normalized_lookup:
            normalized_lookup[norm] = raw_header

    spec = ENTITY_FIELD_SPECS[entity]
    all_fields = [*spec["required"], *spec["optional"]]
    mappings: dict[str, str] = {}
    used_headers: set[str] = set()

    for field in all_fields:
        for alias in _aliases_for(entity, field):
            matched_header = normalized_lookup.get(alias)
            if matched_header and matched_header not in used_headers:
                mappings[field] = matched_header
                used_headers.add(matched_header)
                break
    return mappings


def suggest_entity_and_mappings(
    headers: list[str],
    source_name: str,
    section_name: str,
) -> tuple[str | None, dict[str, str]]:
    """Score candidate entities from name hints and alias matches."""
    name_tokens = set(_normalize_header(f"{Path(source_name).stem}_{section_name}").split("_"))
    best_entity: str | None = None
    best_score = -1
    best_mappings: dict[str, str] = {}

    for entity, spec in ENTITY_FIELD_SPECS.items():
        mappings = _suggest_mappings_for_entity(headers, entity)
        req_hits = sum(1 for req in spec["required"] if req in mappings)
        opt_hits = sum(1 for opt in spec["optional"] if opt in mappings)
        hint_hits = 1 if any(h in name_tokens for h in ENTITY_NAME_HINTS[entity]) else 0
        score = req_hits * 10 + opt_hits * 2 + hint_hits * 8

        # Require at least one meaningful column match or strong name + column signal
        if mappings and score > best_score:
            best_score = score
            best_entity = entity
            best_mappings = mappings

    if best_score < 6:
        return None, {}
    return best_entity, best_mappings


def _build_parsed_table(
    source_id: str,
    source_name: str,
    section_name: str,
    headers: list[str],
    rows: list[dict[str, Any]],
) -> ParsedTable:
    clean_rows = [
        {k: _serialize_cell(v) for k, v in row.items()}
        for row in rows
        if any(val is not None and str(val).strip() != "" for val in row.values())
    ]
    suggested_entity, suggested_mappings = suggest_entity_and_mappings(
        headers, source_name, section_name
    )
    return ParsedTable(
        source_id=source_id,
        source_name=source_name,
        section_name=section_name,
        headers=headers,
        rows=clean_rows,
        suggested_entity=suggested_entity,
        suggested_mappings=suggested_mappings,
        preview_rows=clean_rows[:5],
    )


def _read_text_with_fallback(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="latin-1", errors="replace")


def parse_csv_file(path: Path, source_name: str) -> list[ParsedTable]:
    """Parse a CSV file into a single ParsedTable."""
    text = _read_text_with_fallback(path)
    lines = text.splitlines()
    if not lines:
        return []
    reader = csv.DictReader(lines)
    headers = [h for h in (reader.fieldnames or []) if h is not None and h.strip() != ""]
    if not headers:
        return []
    rows = [{h: row.get(h) for h in headers} for row in reader]
    stem = Path(source_name).stem
    return [_build_parsed_table(source_name, source_name, stem, headers, rows)]


def parse_json_file(path: Path, source_name: str) -> list[ParsedTable]:
    """Parse a JSON file (top-level array or dict of arrays) into ParsedTables."""
    payload = json.loads(_read_text_with_fallback(path))
    stem = Path(source_name).stem

    if isinstance(payload, list):
        dict_rows = [r for r in payload if isinstance(r, dict)]
        if not dict_rows:
            return []
        headers = list(dict.fromkeys(k for row in dict_rows for k in row.keys()))
        return [_build_parsed_table(source_name, source_name, stem, headers, dict_rows)]

    if isinstance(payload, dict):
        tables: list[ParsedTable] = []
        for key, value in payload.items():
            if isinstance(value, list):
                dict_rows = [r for r in value if isinstance(r, dict)]
                if not dict_rows:
                    continue
                headers = list(dict.fromkeys(k for row in dict_rows for k in row.keys()))
                tables.append(
                    _build_parsed_table(
                        f"{source_name}::{key}",
                        source_name,
                        str(key),
                        headers,
                        dict_rows,
                    )
                )
        return tables

    raise ValueError(f"Unsupported JSON structure in {source_name}: expected array or object of arrays.")


def parse_xlsx_file(path: Path, source_name: str) -> list[ParsedTable]:
    """Parse all non-empty worksheets from an Excel .xlsx workbook."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    tables: list[ParsedTable] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            raw_rows = list(ws.iter_rows(values_only=True))
            header_idx = next(
                (i for i, r in enumerate(raw_rows) if any(c is not None and str(c).strip() != "" for c in r)),
                None,
            )
            if header_idx is None:
                continue

            raw_header = raw_rows[header_idx]
            headers: list[str] = []
            col_indices: list[int] = []
            seen: set[str] = set()
            for col_idx, cell in enumerate(raw_header):
                text = str(cell).strip() if cell is not None else ""
                if not text:
                    continue
                if text in seen:
                    text = f"{text}_{col_idx + 1}"
                seen.add(text)
                headers.append(text)
                col_indices.append(col_idx)

            if not headers:
                continue

            dict_rows: list[dict[str, Any]] = []
            for data_row in raw_rows[header_idx + 1 :]:
                record = {
                    header: (data_row[idx] if idx < len(data_row) else None)
                    for header, idx in zip(headers, col_indices)
                }
                if any(val is not None and str(val).strip() != "" for val in record.values()):
                    dict_rows.append(record)

            if dict_rows:
                tables.append(
                    _build_parsed_table(
                        f"{source_name}::{sheet_name}",
                        source_name,
                        sheet_name,
                        headers,
                        dict_rows,
                    )
                )
    finally:
        wb.close()
    return tables


def parse_dbf_file(path: Path, source_name: str) -> list[ParsedTable]:
    """Parse a legacy dBase/FoxPro .dbf accounting table."""
    dbf_table: DBF | None = None
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            dbf_table = DBF(
                str(path),
                encoding=encoding,
                load=True,
                ignore_missing_memofile=True,
            )
            break
        except UnicodeDecodeError:
            continue

    if dbf_table is None:
        dbf_table = DBF(
            str(path),
            encoding="latin-1",
            char_decode_errors="replace",
            load=True,
            ignore_missing_memofile=True,
        )

    headers = list(dbf_table.field_names)
    rows = [dict(rec) for rec in dbf_table]
    if not headers or not rows:
        return []
    stem = Path(source_name).stem
    return [_build_parsed_table(source_name, source_name, stem, headers, rows)]


def _xml_element_to_dict(elem: ET.Element) -> dict[str, Any]:
    row: dict[str, Any] = {str(k): v for k, v in elem.attrib.items()}
    for child in elem:
        if len(child) == 0:
            row[child.tag] = child.text.strip() if child.text else None
        else:
            # Flatten one nested XML level (e.g. <metadata><bank_ref>...</bank_ref></metadata>)
            for grandchild in child:
                if len(grandchild) == 0:
                    row[grandchild.tag] = grandchild.text.strip() if grandchild.text else None
    return row


def parse_xml_file(path: Path, source_name: str) -> list[ParsedTable]:
    """Parse flat or sectioned accounting XML exports safely (disallowing DTD/ENTITY)."""
    raw_text = _read_text_with_fallback(path)
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", raw_text, flags=re.IGNORECASE):
        raise ValueError(f"XML file {source_name} contains disallowed DOCTYPE/ENTITY declarations.")

    root = ET.fromstring(raw_text)
    children = list(root)
    if not children:
        return []

    # Check if root directly contains leaf-bearing record elements (flat table)
    first_has_grandchild_records = any(len(grand) > 0 for child in children for grand in child)
    if not first_has_grandchild_records:
        rows = [_xml_element_to_dict(child) for child in children]
        headers = list(dict.fromkeys(k for r in rows for k in r.keys()))
        if not headers:
            return []
        stem = Path(source_name).stem
        section = stem if len({c.tag for c in children}) == 1 else root.tag
        return [_build_parsed_table(source_name, source_name, section, headers, rows)]

    # Multi-section XML: e.g. <export><customers><customer>...</customer></customers>...</export>
    tables: list[ParsedTable] = []
    for section_elem in children:
        record_elems = list(section_elem)
        if not record_elems:
            continue
        rows = [_xml_element_to_dict(rec) for rec in record_elems]
        headers = list(dict.fromkeys(k for r in rows for k in r.keys()))
        if headers:
            tables.append(
                _build_parsed_table(
                    f"{source_name}::{section_elem.tag}",
                    source_name,
                    section_elem.tag,
                    headers,
                    rows,
                )
            )
    return tables


def safe_extract_zip(zip_path: Path, extract_dir: Path) -> list[tuple[Path, str]]:
    """Extract a ZIP archive enforcing strict Zip Slip, symlink, entry-count, and size guards."""
    extract_root = extract_dir.resolve()
    extract_root.mkdir(parents=True, exist_ok=True)
    extracted: list[tuple[Path, str]] = []
    total_uncompressed = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ZipSecurityError(
                f"ZIP archive has {len(infos)} entries (max allowed is {MAX_ZIP_ENTRIES})."
            )

        for info in infos:
            normalized = info.filename.replace("\\", "/")
            if normalized.startswith("/") or ":" in normalized.split("/", 1)[0]:
                raise ZipSecurityError(f"Unsafe absolute path in ZIP: {info.filename}")

            posix_path = PurePosixPath(normalized)
            if ".." in posix_path.parts:
                raise ZipSecurityError(f"Path traversal ('..') detected in ZIP: {info.filename}")

            if stat.S_ISLNK(info.external_attr >> 16):
                raise ZipSecurityError(f"Symlink entries are not permitted in ZIP: {info.filename}")

            if info.is_dir():
                continue

            if "__MACOSX" in posix_path.parts or posix_path.name.startswith("._"):
                continue

            if info.file_size > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise ZipSecurityError(f"ZIP entry {info.filename} exceeds maximum allowed size.")

            dest = (extract_root / Path(*posix_path.parts)).resolve()
            if not dest.is_relative_to(extract_root):
                raise ZipSecurityError(f"Zip Slip target escaped extraction root: {info.filename}")

            if dest.suffix.lower() not in ALLOWED_DATA_EXTENSIONS:
                continue

            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, dest.open("wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    total_uncompressed += len(chunk)
                    if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise ZipSecurityError(
                            "ZIP archive uncompressed size exceeds 50 MB safety limit."
                        )
                    dst.write(chunk)

            extracted.append((dest, normalized))

    return extracted


def parse_uploaded_file(
    path: Path,
    source_name: str,
    allow_zip: bool = True,
    extract_root: Path | None = None,
) -> list[ParsedTable]:
    """Parse any supported accounting file (or ZIP archive) into ParsedTable objects."""
    ext = path.suffix.lower()
    if ext == ".csv":
        return parse_csv_file(path, source_name)
    if ext == ".json":
        return parse_json_file(path, source_name)
    if ext == ".xlsx":
        return parse_xlsx_file(path, source_name)
    if ext == ".dbf":
        return parse_dbf_file(path, source_name)
    if ext == ".xml":
        return parse_xml_file(path, source_name)
    if ext == ".zip":
        if not allow_zip:
            raise ZipSecurityError(f"Nested ZIP archives are not allowed: {source_name}")
        target_dir = extract_root or (path.parent / f"{path.stem}_extracted")
        members = safe_extract_zip(path, target_dir)
        tables: list[ParsedTable] = []
        for member_path, member_name in members:
            tables.extend(
                parse_uploaded_file(
                    member_path,
                    source_name=f"{source_name}/{member_name}",
                    allow_zip=False,
                )
            )
        return tables
    raise ValueError(f"Unsupported file format '{ext}' for {source_name}.")
