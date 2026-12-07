"""Tests for multi-format accounting file parsers, alias mapping, and ZIP security."""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import openpyxl
import pytest

from ingestion.parsers import (
    MAX_ZIP_ENTRIES,
    ZipSecurityError,
    parse_uploaded_file,
)


def _write_minimal_dbf(path: Path, fields: list[tuple[str, str, int, int]], rows: list[dict[str, str]]) -> None:
    """Create a valid binary dBase III .dbf file for parser testing."""
    num_records = len(rows)
    header_len = 32 + 32 * len(fields) + 1
    record_len = 1 + sum(size for _, _, size, _ in fields)

    header = bytearray(32)
    header[0] = 0x03  # dBase III without memo
    header[1:4] = bytes([26, 11, 25])
    struct.pack_into("<IHH", header, 4, num_records, header_len, record_len)

    field_defs = bytearray()
    for name, ftype, size, decimals in fields:
        desc = bytearray(32)
        encoded = name.encode("ascii")[:11]
        desc[: len(encoded)] = encoded
        desc[11] = ord(ftype)
        desc[16] = size
        desc[17] = decimals
        field_defs.extend(desc)

    body = bytearray()
    for row in rows:
        body.append(0x20)  # active record marker
        for name, ftype, size, _ in fields:
            val = str(row.get(name, ""))
            if ftype == "N":
                padded = val.rjust(size)[:size]
            else:
                padded = val.ljust(size)[:size]
            body.extend(padded.encode("latin-1"))
    body.append(0x1A)  # EOF

    path.write_bytes(bytes(header) + bytes(field_defs) + b"\r" + bytes(body))


def test_parse_xlsx_multisheet_and_alias_automapping(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "chandni_export.xlsx"
    wb = openpyxl.Workbook()

    ws_inv = wb.active
    ws_inv.title = "Sales_Bills"
    ws_inv.append(["bill_no", "party_name", "bill_date", "grand_total"])
    ws_inv.append(["BILL-01", "Mehta Traders", "2026-11-10", 12500.50])

    ws_pay = wb.create_sheet("Receipts")
    ws_pay.append(["receipt_no", "inv_no", "receipt_date", "received_amount", "mode"])
    ws_pay.append(["RCPT-01", "BILL-01", "2026-11-20", 5000.00, "UPI"])
    wb.save(xlsx_path)

    tables = parse_uploaded_file(xlsx_path, source_name="chandni_export.xlsx")
    assert len(tables) == 2

    inv_tbl, pay_tbl = tables
    assert inv_tbl.suggested_entity == "invoices"
    assert inv_tbl.suggested_mappings["invoice_id"] == "bill_no"
    assert inv_tbl.suggested_mappings["customer_name"] == "party_name"
    assert inv_tbl.suggested_mappings["invoice_date"] == "bill_date"
    assert inv_tbl.suggested_mappings["invoice_amount"] == "grand_total"
    assert inv_tbl.rows[0]["bill_no"] == "BILL-01"

    assert pay_tbl.suggested_entity == "payments"
    assert pay_tbl.suggested_mappings["payment_id"] == "receipt_no"
    assert pay_tbl.suggested_mappings["invoice_id"] == "inv_no"
    assert pay_tbl.suggested_mappings["payment_date"] == "receipt_date"
    assert pay_tbl.suggested_mappings["amount_paid"] == "received_amount"
    assert pay_tbl.suggested_mappings["payment_method"] == "mode"


def test_parse_dbf_legacy_file(tmp_path: Path) -> None:
    dbf_path = tmp_path / "parties.dbf"
    _write_minimal_dbf(
        dbf_path,
        fields=[
            ("PARTY_ID", "C", 12, 0),
            ("PARTY_NAME", "C", 24, 0),
            ("LIMIT", "N", 10, 2),
        ],
        rows=[
            {"PARTY_ID": "CUST-901", "PARTY_NAME": "Sunrise Hardware", "LIMIT": "75000.00"},
        ],
    )

    tables = parse_uploaded_file(dbf_path, source_name="parties.dbf")
    assert len(tables) == 1
    tbl = tables[0]
    assert tbl.suggested_entity == "customers"
    assert tbl.suggested_mappings["customer_id"] == "PARTY_ID"
    assert tbl.suggested_mappings["customer_name"] == "PARTY_NAME"
    assert tbl.suggested_mappings["credit_limit"] == "LIMIT"
    assert tbl.rows[0]["PARTY_NAME"] == "Sunrise Hardware"


def test_parse_xml_export_and_reject_entity_declarations(tmp_path: Path) -> None:
    xml_path = tmp_path / "tally_export.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
        <export>
          <invoices>
            <invoice>
              <voucher_no>INV-701</voucher_no>
              <buyer>Omega Logistics</buyer>
              <bill_date>2026-11-12</bill_date>
              <total>4200.00</total>
            </invoice>
          </invoices>
        </export>
        """,
        encoding="utf-8",
    )
    tables = parse_uploaded_file(xml_path, source_name="tally_export.xml")
    assert len(tables) == 1
    assert tables[0].suggested_entity == "invoices"
    assert tables[0].rows[0]["voucher_no"] == "INV-701"

    xxe_path = tmp_path / "xxe.xml"
    xxe_path.write_text('<!DOCTYPE foo [<!ENTITY x "bar">]><rows/>', encoding="utf-8")
    with pytest.raises(ValueError, match="DOCTYPE/ENTITY"):
        parse_uploaded_file(xxe_path, source_name="xxe.xml")


def test_parse_zip_with_mixed_formats(tmp_path: Path) -> None:
    dbf_path = tmp_path / "brokers.dbf"
    _write_minimal_dbf(
        dbf_path,
        fields=[("AGENT_ID", "C", 10, 0), ("AGENT_NAME", "C", 20, 0)],
        rows=[{"AGENT_ID": "BRK-91", "AGENT_NAME": "Vikram Mehta"}],
    )

    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(dbf_path, arcname="brokers.dbf")
        zf.writestr(
            "invoices.csv",
            "bill_no,buyer,bill_date,grand_total\nINV-88,Deccan Supply,2026-11-15,9100.00\n",
        )
        zf.writestr(
            "payments.json",
            json.dumps([{"payment_id": "P-1", "invoice_id": "INV-88", "payment_date": "2026-11-20", "amount_paid": "1000.00"}]),
        )

    tables = parse_uploaded_file(zip_path, source_name="bundle.zip")
    entities = {t.suggested_entity for t in tables}
    assert entities == {"brokers", "invoices", "payments"}


def test_zip_slip_and_entry_limit_rejected(tmp_path: Path) -> None:
    slip_zip = tmp_path / "evil_slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../../etc/passwd.csv", "a,b\n1,2\n")

    with pytest.raises(ZipSecurityError, match="Path traversal"):
        parse_uploaded_file(slip_zip, source_name="evil_slip.zip")

    abs_zip = tmp_path / "evil_abs.zip"
    with zipfile.ZipFile(abs_zip, "w") as zf:
        zf.writestr("/tmp/evil.csv", "a,b\n1,2\n")

    with pytest.raises(ZipSecurityError, match="absolute path"):
        parse_uploaded_file(abs_zip, source_name="evil_abs.zip")

    many_zip = tmp_path / "too_many.zip"
    with zipfile.ZipFile(many_zip, "w") as zf:
        for i in range(MAX_ZIP_ENTRIES + 1):
            zf.writestr(f"file_{i}.csv", "a\n1\n")

    with pytest.raises(ZipSecurityError, match="entries"):
        parse_uploaded_file(many_zip, source_name="too_many.zip")


def test_parse_camelcase_online_retail_headers(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "Online Retail.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Online Retail"
    ws.append([
        "InvoiceNo",
        "StockCode",
        "Description",
        "Quantity",
        "InvoiceDate",
        "UnitPrice",
        "CustomerID",
        "Country",
    ])
    ws.append(["536365", "85123A", "WHITE HANGING HEART", 6, "2026-11-01", 2.55, "17850", "United Kingdom"])
    wb.save(xlsx_path)

    tables = parse_uploaded_file(xlsx_path, source_name="Online Retail.xlsx")
    assert len(tables) == 1
    tbl = tables[0]
    assert tbl.suggested_entity == "invoices"
    assert tbl.suggested_mappings["invoice_id"] == "InvoiceNo"
    assert tbl.suggested_mappings["sku"] == "StockCode"
    assert tbl.suggested_mappings["product_name"] == "Description"
    assert tbl.suggested_mappings["quantity"] == "Quantity"
    assert tbl.suggested_mappings["invoice_date"] == "InvoiceDate"
    assert tbl.suggested_mappings["unit_price"] == "UnitPrice"
    assert tbl.suggested_mappings["customer_id"] == "CustomerID"
