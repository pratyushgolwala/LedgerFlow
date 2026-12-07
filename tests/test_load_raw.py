"""Integration tests for the LedgerFlow PostgreSQL raw ingestion loader."""

from __future__ import annotations

import getpass
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus

import psycopg

from ingestion.generate_data import generate_all
from ingestion.load_raw import TABLE_SPECS, load_all

TEST_DB_NAME = "ledgerflow_test"


def _admin_dsn(dbname: str = "postgres") -> str:
    host = os.environ.get("PGHOST", "localhost")
    port = os.environ.get("PGPORT", "5432")
    user = os.environ.get("PGUSER", getpass.getuser())
    password = os.environ.get("PGPASSWORD", "")
    auth = f"{quote_plus(user)}:{quote_plus(password)}" if password else quote_plus(user)
    return f"postgresql://{auth}@{host}:{port}/{dbname}"


class LoadRawTests(unittest.TestCase):
    """Test raw PostgreSQL loading, JSONB handling, idempotency, and failure logging."""

    def setUp(self) -> None:
        with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
            conn.execute(f"CREATE DATABASE {TEST_DB_NAME}")
        self.test_dsn = _admin_dsn(TEST_DB_NAME)

    def tearDown(self) -> None:
        with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")

    def test_load_idempotency_reload_and_null_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw_root = Path(tmp)
            expected = generate_all(raw_root, seed=42, as_of=date(2026, 11, 25))

            # 1. First load inserts all Batch 1 + Batch 2 rows
            first_run = load_all(dsn=self.test_dsn, raw_root=raw_root)
            self.assertTrue(all(item["status"] == "loaded" for item in first_run))

            # 2. Second run without --reload skips already-succeeded batches cleanly
            second_run = load_all(dsn=self.test_dsn, raw_root=raw_root)
            self.assertTrue(all(item["status"] == "skipped" for item in second_run))

            # 3. Verify exact total counts, empty CSV -> NULL conversion, and JSONB metadata
            with psycopg.connect(self.test_dsn) as conn:
                for spec in TABLE_SPECS:
                    expected_total = sum(
                        batch_counts[spec.filename] for batch_counts in expected.values()
                    )
                    actual_total = conn.execute(
                        f"SELECT COUNT(*) FROM raw.{spec.table_name}"
                    ).fetchone()[0]
                    self.assertEqual(actual_total, expected_total, f"Count mismatch in raw.{spec.table_name}")

                null_brokers = conn.execute(
                    "SELECT COUNT(*) FROM raw.invoices WHERE broker_id IS NULL"
                ).fetchone()[0]
                self.assertGreater(null_brokers, 0, "Empty CSV strings should load as SQL NULL")

                jsonb_currency = conn.execute(
                    "SELECT metadata ->> 'currency' FROM raw.payments LIMIT 1"
                ).fetchone()[0]
                self.assertEqual(jsonb_currency, "USD")

                # Preserves whitespace noise in raw text for dbt staging to clean
                untrimmed = conn.execute(
                    "SELECT COUNT(*) FROM raw.payments WHERE payment_method <> TRIM(payment_method)"
                ).fetchone()[0]
                self.assertGreater(untrimmed, 0)

                audit_rows = conn.execute(
                    "SELECT COUNT(*) FROM raw.ingestion_batches WHERE status = 'success'"
                ).fetchone()[0]
                self.assertEqual(audit_rows, 12)

            # 4. --reload replaces existing batch rows without doubling row counts
            reload_run = load_all(dsn=self.test_dsn, raw_root=raw_root, batch_filter="2026-11-25", reload=True)
            self.assertTrue(all(item["status"] == "loaded" for item in reload_run))
            with psycopg.connect(self.test_dsn) as conn:
                total_invoices = conn.execute("SELECT COUNT(*) FROM raw.invoices").fetchone()[0]
                self.assertEqual(
                    total_invoices,
                    expected["2026-11-24"]["invoices.csv"] + expected["2026-11-25"]["invoices.csv"],
                )

    def test_failed_batch_records_audit_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw_root = Path(tmp)
            generate_all(raw_root, seed=42, as_of=date(2026, 11, 25))
            # Corrupt Batch 2 payments.json into a JSON object instead of an array
            bad_payments = raw_root / "2026-11-25" / "payments.json"
            bad_payments.write_text(json.dumps({"broken": True}), encoding="utf-8")

            with self.assertRaises(ValueError):
                load_all(dsn=self.test_dsn, raw_root=raw_root, batch_filter="2026-11-25")

            with psycopg.connect(self.test_dsn) as conn:
                row = conn.execute(
                    """
                    SELECT status, row_count, error_message
                    FROM raw.ingestion_batches
                    WHERE batch_id = '2026-11-25' AND table_name = 'payments'
                    """
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row[0], "failed")
                self.assertEqual(row[1], 0)
                self.assertIn("Expected JSON array", row[2])


if __name__ == "__main__":
    unittest.main()
