"""Integration tests for upload template, inspect, custom run, and demo reset."""

from __future__ import annotations

import io
import zipfile

import openpyxl
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def test_download_upload_templates() -> None:
    xlsx_res = client.get("/api/upload/template?format=xlsx")
    assert xlsx_res.status_code == 200
    assert xlsx_res.headers["content-disposition"] == 'attachment; filename="ledgerflow_template.xlsx"'
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_res.content), read_only=True)
    assert set(wb.sheetnames) == {
        "brokers",
        "products",
        "customers",
        "invoices",
        "payments",
        "credit_notes",
    }
    wb.close()

    zip_res = client.get("/api/upload/template?format=zip")
    assert zip_res.status_code == 200
    assert zip_res.headers["content-disposition"] == 'attachment; filename="ledgerflow_template.zip"'
    with zipfile.ZipFile(io.BytesIO(zip_res.content), "r") as zf:
        assert set(zf.namelist()) == {
            "brokers.csv",
            "products.csv",
            "customers.csv",
            "invoices.csv",
            "payments.json",
            "credit_notes.json",
        }


def test_upload_inspect_validation_and_zip_slip_rejection() -> None:
    bad_ext = client.post(
        "/api/upload/inspect",
        files={"files": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 400

    slip_buf = io.BytesIO()
    with zipfile.ZipFile(slip_buf, "w") as zf:
        zf.writestr("../escape.csv", "a,b\n1,2\n")
    slip_res = client.post(
        "/api/upload/inspect",
        files={"files": ("evil.zip", slip_buf.getvalue(), "application/zip")},
    )
    assert slip_res.status_code == 400
    assert "Path traversal" in slip_res.json()["detail"]


def test_upload_run_validation_errors_and_custom_to_demo_lifecycle() -> None:
    # 1. Bad date fails validation cleanly BEFORE touching the live database
    bad_csv = b"bill_no,party_name,bill_date,grand_total\nINV-BAD,Test Co,not-a-date,500.00\n"
    inspect_bad = client.post(
        "/api/upload/inspect",
        files={"files": ("bad.csv", bad_csv, "text/csv")},
    )
    assert inspect_bad.status_code == 200
    bad_payload = inspect_bad.json()
    bad_tbl = bad_payload["tables"][0]

    bad_run = client.post(
        "/api/upload/run",
        json={
            "upload_id": bad_payload["upload_id"],
            "mappings": [
                {
                    "source_id": bad_tbl["source_id"],
                    "target_entity": "invoices",
                    "column_map": bad_tbl["suggested_mappings"],
                }
            ],
        },
    )
    assert bad_run.status_code == 422
    assert "invalid date" in bad_run.json()["detail"]

    # Confirm live demo DB stayed intact after rejected upload
    assert client.get("/api/receivables/summary").json()["dataset_mode"] == "demo"

    # 2. Upload an invoices-only CSV (synthesizing customers/products & empty optional feeds)
    try:
        custom_csv = (
            "bill_no,party_name,bill_date,due_date,grand_total,status\n"
            "INV-C1,Chandni Hardware,2026-11-01,2026-12-01,1000.00,issued\n"
            "INV-C2,Kaveri Traders,2026-10-01,2026-10-31,2500.00,overdue\n"
        ).encode("utf-8")

        inspect_ok = client.post(
            "/api/upload/inspect",
            files={"files": ("chandni_bills.csv", custom_csv, "text/csv")},
        )
        assert inspect_ok.status_code == 200
        ok_data = inspect_ok.json()
        tbl = ok_data["tables"][0]
        assert tbl["suggested_entity"] == "invoices"

        run_res = client.post(
            "/api/upload/run",
            json={
                "upload_id": ok_data["upload_id"],
                "mappings": [
                    {
                        "source_id": tbl["source_id"],
                        "target_entity": "invoices",
                        "column_map": tbl["suggested_mappings"],
                    }
                ],
            },
        )
        assert run_res.status_code == 200
        run_body = run_res.json()
        assert run_body["dataset_mode"] == "custom"
        assert run_body["as_of_date"] == "2026-11-01"
        assert run_body["row_counts"]["invoices"] == 2
        assert run_body["row_counts"]["customers"] == 2
        assert run_body["dbt_passed"] == run_body["dbt_total"]
        assert run_body["dbt_total"] > 0

        summary = client.get("/api/receivables/summary").json()
        assert summary["dataset_mode"] == "custom"
        assert summary["as_of_date"] == "2026-11-01"
        assert summary["active_invoices"] == 2
        assert summary["total_invoiced"] == 3500.0
        assert summary["overdue_balance"] == 2500.0
    finally:
        # 3. Always restore the 2-batch synthetic demo dataset cleanly
        reset_res = client.post("/api/pipeline/reset")
        assert reset_res.status_code == 200
        reset_body = reset_res.json()
        assert reset_body["dataset_mode"] == "demo"
        assert reset_body["as_of_date"] == "2026-11-25"
        assert reset_body["dbt_passed"] == 84
        assert reset_body["dbt_total"] == 84

        restored = client.get("/api/receivables/summary").json()
        assert restored["dataset_mode"] == "demo"
        assert restored["active_invoices"] == 402
