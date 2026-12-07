"""Pytest suite for LedgerFlow FastAPI endpoints."""

from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_receivables_summary_endpoint() -> None:
    response = client.get("/api/receivables/summary")
    assert response.status_code == 200

    payload = response.json()
    assert payload["as_of_date"] == "2026-11-25"
    assert payload["dataset_mode"] == "demo"
    assert payload["active_invoices"] > 0
    assert payload["total_invoiced"] > 0
    assert payload["open_balance"] >= payload["overdue_balance"] >= 0
    assert 0 <= payload["overdue_pct"] <= 100
    assert payload["dso"] >= 0

    buckets = [row["aging_bucket"] for row in payload["aging_breakdown"]]
    assert buckets == ["paid", "current", "0-30", "31-60", "61-90", "90+"]

    bucket_open_sum = round(sum(row["open_balance"] for row in payload["aging_breakdown"]), 2)
    assert bucket_open_sum == payload["open_balance"]


def test_receivables_trends_endpoint() -> None:
    response = client.get("/api/receivables/trends")
    assert response.status_code == 200

    items = response.json()["items"]
    assert len(items) >= 4
    months = [item["month"] for item in items]
    assert months == sorted(months)
    assert all(item["invoiced_amount"] >= 0 and item["collected_amount"] >= 0 for item in items)
    assert sum(item["invoice_count"] for item in items) == 402


def test_receivables_risk_endpoint() -> None:
    response = client.get("/api/receivables/risk?limit=5")
    assert response.status_code == 200

    payload = response.json()
    customers = payload["customers"]
    brokers = payload["brokers"]
    direct = payload["direct_sales"]

    assert len(customers) == 5
    overdue_values = [c["overdue_balance"] for c in customers]
    assert overdue_values == sorted(overdue_values, reverse=True)
    assert all(c["credit_utilization_pct"] >= 0 for c in customers)

    assert len(brokers) == 5
    assert all(b["broker_id"] and b["broker_id"].startswith("BRK-") for b in brokers)
    assert direct["label"] == "Direct House Sales"
    assert direct["invoice_count"] > 0


def test_receivables_filters_endpoint() -> None:
    response = client.get("/api/receivables/filters")
    assert response.status_code == 200

    payload = response.json()
    customers = payload["customers"]
    brokers = payload["brokers"]

    assert len(customers) > 10
    assert len(brokers) > 10
    assert [c["customer_name"] for c in customers] == sorted(
        c["customer_name"] for c in customers
    )
    assert all(c["customer_id"] and c["customer_name"] for c in customers)
    assert all(b["broker_id"] and b["broker_name"] and b["region"] for b in brokers)


def test_invoices_pagination_and_filters() -> None:
    res = client.get("/api/invoices?aging_bucket=90%2B&overdue_only=true&limit=5&offset=0")
    assert res.status_code == 200
    data = res.json()
    assert data["total_count"] == 9
    assert len(data["items"]) == 5
    assert all(item["aging_bucket"] == "90+" and item["is_overdue"] for item in data["items"])

    direct_res = client.get("/api/invoices?broker_id=DIRECT&limit=10")
    assert direct_res.status_code == 200
    direct_data = direct_res.json()
    assert direct_data["total_count"] > 0
    assert all(item["broker_id"] is None and item["is_direct_sale"] for item in direct_data["items"])

    empty_res = client.get("/api/invoices?customer_id=CUST-DOES-NOT-EXIST")
    assert empty_res.status_code == 200
    assert empty_res.json()["total_count"] == 0
    assert empty_res.json()["items"] == []


def test_invoices_export_csv_endpoint() -> None:
    res = client.get("/api/invoices/export?aging_bucket=90%2B&overdue_only=true")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert res.headers["content-disposition"] == 'attachment; filename="ledgerflow_invoices.csv"'

    rows = list(csv.DictReader(io.StringIO(res.text)))
    assert len(rows) == 9
    assert all(row["aging_bucket"] == "90+" and row["is_overdue"] == "True" for row in rows)


def test_pipeline_health_endpoint() -> None:
    response = client.get("/api/pipeline/health")
    assert response.status_code == 200

    payload = response.json()
    assert payload["as_of_date"] == "2026-11-25"
    assert payload["dataset_mode"] == "demo"
    batch_ids = [b["batch_id"] for b in payload["batches"]]
    assert "2026-11-24" in batch_ids
    assert "2026-11-25" in batch_ids
    assert len(payload["table_runs"]) == 12

    dbt = payload["dbt"]
    assert dbt["available"] is True
    assert dbt["dbt_command"] == "test"
    assert dbt["total"] == 84
    assert dbt["passed"] == 84
    assert dbt["failed"] == 0


def test_pipeline_scd2_changes_endpoint() -> None:
    response = client.get("/api/pipeline/scd2-changes")
    assert response.status_code == 200

    items = response.json()["items"]
    assert len(items) > 0
    entity_types = {item["entity_type"] for item in items}
    assert entity_types == {"customer", "broker"}
    assert all(item["old_value"] != item["new_value"] for item in items)
    assert any(item["entity_id"] == "CUST-0001" and item["field_changed"] == "credit_limit" for item in items)
    assert any(item["entity_id"] == "BRK-001" and item["field_changed"] == "commission_rate" for item in items)


def test_pipeline_health_missing_run_results_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBT_RUN_RESULTS_PATH", "/tmp/ledgerflow-does-not-exist.json")
    response = client.get("/api/pipeline/health")
    assert response.status_code == 200

    dbt = response.json()["dbt"]
    assert dbt["available"] is False
    assert dbt["total"] == 0
    assert dbt["results"] == []
