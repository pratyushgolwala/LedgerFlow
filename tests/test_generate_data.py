"""Verification tests for the LedgerFlow synthetic messy ERP data generator."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from ingestion.generate_data import CSV_SCHEMAS, generate_all


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _read_json(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _dedupe_latest(rows: list[dict], pk_field: str) -> dict[str, dict]:
    """Deduplicate by PK keeping the record with the newest updated_at."""
    latest: dict[str, dict] = {}
    for row in rows:
        pk = row[pk_field]
        if pk not in latest or row["updated_at"] >= latest[pk]["updated_at"]:
            latest[pk] = row
    return latest


class GenerateDataTests(unittest.TestCase):
    """Validate schema compliance, controlled messiness, and financial invariants."""

    def test_outputs_and_reproducibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            dir_a = Path(tmp_a)
            dir_b = Path(tmp_b)
            generate_all(dir_a, seed=42, as_of=date(2026, 11, 25))
            generate_all(dir_b, seed=42, as_of=date(2026, 11, 25))

            expected_files = [
                "brokers.csv",
                "products.csv",
                "customers.csv",
                "invoices.csv",
                "payments.json",
                "credit_notes.json",
            ]
            for batch in ("2026-11-24", "2026-11-25"):
                for filename in expected_files:
                    file_a = dir_a / batch / filename
                    file_b = dir_b / batch / filename
                    self.assertTrue(file_a.exists(), f"Missing {file_a}")
                    self.assertEqual(
                        file_a.read_text(encoding="utf-8"),
                        file_b.read_text(encoding="utf-8"),
                        f"Non-deterministic output in {batch}/{filename}",
                    )

    def test_schema_messiness_and_financial_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_all(root, seed=42, as_of=date(2026, 11, 25))
            b1 = root / "2026-11-24"
            b2 = root / "2026-11-25"

            # 1. Verify exact CSV headers
            for table_name, expected_cols in CSV_SCHEMAS.items():
                cols, _ = _read_csv(b1 / f"{table_name}.csv")
                self.assertEqual(cols, expected_cols)

            _, b1_brokers = _read_csv(b1 / "brokers.csv")
            _, b1_customers = _read_csv(b1 / "customers.csv")
            _, b1_invoices = _read_csv(b1 / "invoices.csv")
            b1_payments = _read_json(b1 / "payments.json")
            b1_credits = _read_json(b1 / "credit_notes.json")

            _, b2_brokers = _read_csv(b2 / "brokers.csv")
            _, b2_customers = _read_csv(b2 / "customers.csv")
            _, b2_invoices = _read_csv(b2 / "invoices.csv")
            b2_payments = _read_json(b2 / "payments.json")
            b2_credits = _read_json(b2 / "credit_notes.json")

            # 2. Verify intentional messiness in Batch 1
            cust_counts = Counter(row["customer_id"] for row in b1_customers)
            inv_counts = Counter(row["invoice_id"] for row in b1_invoices)
            pay_counts = Counter(row["payment_id"] for row in b1_payments)
            self.assertTrue(any(c > 1 for c in cust_counts.values()), "Expected duplicate customers")
            self.assertTrue(any(c > 1 for c in inv_counts.values()), "Expected duplicate invoices")
            self.assertTrue(any(c > 1 for c in pay_counts.values()), "Expected duplicate payments")

            self.assertTrue(
                any(row["city"] != row["city"].strip() for row in b1_customers if row["city"]),
                "Expected whitespace noise in customer cities",
            )
            self.assertTrue(
                any(row["broker_id"] == "" for row in b1_invoices),
                "Expected null broker_id on direct invoices",
            )
            self.assertTrue(
                any(row["metadata"]["bank_ref"] is None for row in b1_payments),
                "Expected null bank_ref in payment metadata",
            )
            statuses = {row["payment_status"].strip().lower() for row in b1_payments}
            self.assertEqual(statuses, {"settled", "pending", "failed"})

            # 3. Verify money values in JSON are serialized as strings
            self.assertTrue(all(isinstance(row["amount_paid"], str) for row in b1_payments))
            self.assertTrue(all(isinstance(row["credit_amount"], str) for row in b1_credits))

            # 4. Verify cumulative financial invariants across Batch 1 + Batch 2
            all_invoices = _dedupe_latest(b1_invoices + b2_invoices, "invoice_id")
            all_payments = _dedupe_latest(b1_payments + b2_payments, "payment_id")
            all_credits = _dedupe_latest(b1_credits + b2_credits, "credit_note_id")

            settled_by_inv: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            for pay in all_payments.values():
                self.assertIn(pay["invoice_id"], all_invoices)
                if pay["payment_status"].strip().lower() == "settled":
                    settled_by_inv[pay["invoice_id"]] += Decimal(pay["amount_paid"])

            approved_cr_by_inv: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
            for cn in all_credits.values():
                self.assertIn(cn["invoice_id"], all_invoices)
                if cn["status"].strip().lower() == "approved":
                    approved_cr_by_inv[cn["invoice_id"]] += Decimal(cn["credit_amount"])

            for inv_id, inv in all_invoices.items():
                expected_amt = Decimal(inv["quantity"]) * Decimal(inv["unit_price"])
                inv_amt = Decimal(inv["invoice_amount"])
                self.assertEqual(inv_amt, expected_amt)

                total_applied = settled_by_inv[inv_id] + approved_cr_by_inv[inv_id]
                self.assertLessEqual(
                    total_applied,
                    inv_amt,
                    f"Over-settled invoice {inv_id}: {total_applied} > {inv_amt}",
                )
                if inv["status"].strip().lower() == "void":
                    self.assertEqual(total_applied, Decimal("0.00"))

            # 5. Verify SCD Type 2 updates exist in Batch 2 for existing customers & brokers
            b1_cust_latest = _dedupe_latest(b1_customers, "customer_id")
            b2_cust_latest = _dedupe_latest(b2_customers, "customer_id")
            mutated_customers = [
                cid
                for cid, row in b2_cust_latest.items()
                if cid in b1_cust_latest and row["updated_at"] > b1_cust_latest[cid]["updated_at"]
            ]
            self.assertGreaterEqual(len(mutated_customers), 5)

            b1_brk_latest = _dedupe_latest(b1_brokers, "broker_id")
            b2_brk_latest = _dedupe_latest(b2_brokers, "broker_id")
            mutated_brokers = [
                bid
                for bid, row in b2_brk_latest.items()
                if bid in b1_brk_latest and row["updated_at"] > b1_brk_latest[bid]["updated_at"]
            ]
            self.assertGreaterEqual(len(mutated_brokers), 2)


if __name__ == "__main__":
    unittest.main()
