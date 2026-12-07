"""Synthetic messy B2B wholesale ERP data generator for LedgerFlow.

Generates two deterministic raw batch drops using only the Python standard library:
- Batch 1 (initial backfill): master records + 135 days of invoices, payments, credit notes.
- Batch 2 (incremental delta): new records, late payments, and SCD Type 2 master mutations.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import random
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from shared.logger import get_logger

logger = get_logger(__name__)

CENT = Decimal("0.01")
RATE_UNIT = Decimal("0.0001")

BROKER_FIRST_NAMES = [
    "Aarav", "Meera", "Vikram", "Ananya", "Rohan", "Priya",
    "Karthik", "Neha", "Siddharth", "Divya", "Arjun", "Kavya", "Nikhil",
]
BROKER_LAST_NAMES = [
    "Sharma", "Patel", "Nair", "Mehta", "Kulkarni", "Reddy",
    "Iyer", "Desai", "Verma", "Kapoor", "Joshi", "Rao", "Malhotra",
]
REGIONS = ["North", "South", "West", "East"]

PRODUCT_CATALOG: list[tuple[str, str, str, str]] = [
    ("Industrial Packaging", "Corrugated Shipping Box 18x12x12", "box", "42.50"),
    ("Industrial Packaging", "Heavy Duty Stretch Wrap Roll", "roll", "28.00"),
    ("Industrial Packaging", "Euro Heat-Treated Wood Pallet", "pallet", "64.00"),
    ("Industrial Packaging", "Reinforced Kraft Packing Tape", "carton", "36.75"),
    ("Industrial Packaging", "Bubble Cushioning Roll 100m", "roll", "31.20"),
    ("Industrial Packaging", "Polyester Strapping Band 16mm", "coil", "54.90"),
    ("Fasteners & Hardware", "Stainless Hex Bolt M10 Pack", "box", "24.80"),
    ("Fasteners & Hardware", "Galvanized Anchor Bolt 12mm", "box", "39.40"),
    ("Fasteners & Hardware", "Nylon Lock Nut Assortment", "box", "19.60"),
    ("Fasteners & Hardware", "Heavy Gauge Shelf Bracket", "carton", "88.00"),
    ("Fasteners & Hardware", "Industrial Rivet Kit 500pc", "box", "46.25"),
    ("Fasteners & Hardware", "Steel Flat Washer Bulk 10kg", "kg", "33.50"),
    ("Electrical Supplies", "Armored Copper Cable 3C 100m", "coil", "215.00"),
    ("Electrical Supplies", "Industrial Circuit Breaker 32A", "unit", "49.90"),
    ("Electrical Supplies", "Weatherproof Junction Box IP65", "carton", "74.00"),
    ("Electrical Supplies", "LED High-Bay Warehouse Lamp 150W", "unit", "118.50"),
    ("Electrical Supplies", "DIN Rail Terminal Block Pack", "box", "27.30"),
    ("Electrical Supplies", "PVC Conduit Pipe 25mm Bundle", "bundle", "62.00"),
    ("Safety Gear", "High-Visibility Reflective Vest", "carton", "95.00"),
    ("Safety Gear", "Cut-Resistant Nitrile Gloves", "box", "58.40"),
    ("Safety Gear", "Polycarbonate Safety Goggles", "box", "44.00"),
    ("Safety Gear", "Steel-Toe Industrial Work Boots", "pair", "76.50"),
    ("Safety Gear", "ABS Hard Hat Ratchet Suspension", "carton", "132.00"),
    ("Safety Gear", "First Aid Wall Station Kit", "unit", "84.00"),
    ("Adhesives & Chemicals", "Epoxy Structural Adhesive 5L", "can", "92.00"),
    ("Adhesives & Chemicals", "Silicone Industrial Sealant Case", "carton", "68.50"),
    ("Adhesives & Chemicals", "Heavy Duty Degreaser Drum 20L", "drum", "110.00"),
    ("Adhesives & Chemicals", "Threadlocker Medium Strength 250ml", "box", "79.20"),
    ("Adhesives & Chemicals", "Anti-Corrosion Metal Primer 10L", "can", "105.00"),
    ("Adhesives & Chemicals", "Thermal Transfer Label Adhesive", "roll", "41.80"),
]

CUSTOMER_PREFIXES = [
    "Apex", "Bharat", "Crown", "Deccan", "Everest", "Frontier", "Global",
    "Horizon", "Indus", "Jupiter", "Keystone", "Liberty", "Metro", "Nova",
    "Omega", "Pacific", "Quantum", "Reliable", "Summit", "Titan", "United",
    "Vanguard", "Western", "Zenith",
]
CUSTOMER_SUFFIXES = [
    "Distributors", "Supply Co", "Trading Corp", "Enterprises",
    "Wholesale Ltd", "Logistics", "Industries", "Merchants",
]
CITIES = [
    "Mumbai", "Pune", "Bengaluru", "Chennai", "Delhi",
    "Ahmedabad", "Hyderabad", "Kolkata", "Surat", "Jaipur",
]
SEGMENTS = ["Manufacturing", "Retail Chain", "Construction", "Logistics"]
PAYMENT_TERMS = [30, 45, 60]
RISK_TIERS = ["Low", "Medium", "High"]
PAYMENT_METHODS = ["ach", "wire", "neft", "rtgs", "check"]
CREDIT_REASONS = [
    "damaged_goods",
    "pricing_adjustment",
    "short_shipment",
    "volume_rebate",
]

CSV_SCHEMAS: dict[str, list[str]] = {
    "brokers": [
        "broker_id",
        "broker_name",
        "region",
        "commission_rate",
        "is_active",
        "updated_at",
    ],
    "products": [
        "product_id",
        "sku",
        "product_name",
        "category",
        "unit_of_measure",
        "base_unit_price",
        "is_active",
        "updated_at",
    ],
    "customers": [
        "customer_id",
        "default_broker_id",
        "customer_name",
        "city",
        "segment",
        "payment_terms_days",
        "credit_limit",
        "risk_tier",
        "updated_at",
    ],
    "invoices": [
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
    ],
}


def quantize_money(value: Decimal) -> Decimal:
    """Round a monetary Decimal cleanly to two decimal places."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def money_str(value: Decimal) -> str:
    """Serialize a Decimal monetary value as a 2-decimal string (never float)."""
    return f"{quantize_money(value):.2f}"


def iso_ts(day: date, hour: int = 8, minute: int = 0) -> str:
    """Format a UTC ISO-8601 timestamp string for a given date and time."""
    dt = datetime.combine(day, time(hour, minute), tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def messy_text(rng: random.Random, value: str, prob: float = 0.28) -> str:
    """Inject realistic casing and whitespace inconsistencies into string fields."""
    if rng.random() >= prob:
        return value
    mode = rng.choice(["upper_pad", "lower_pad", "title_space", "mixed"])
    if mode == "upper_pad":
        return f"  {value.upper()} "
    if mode == "lower_pad":
        return f" {value.lower()}  "
    if mode == "title_space":
        return f"  {value.title()}"
    return value.swapcase()


def messy_bool_str(rng: random.Random, flag: bool) -> str:
    """Format a boolean with occasional ERP-style casing noise."""
    base = "true" if flag else "false"
    if rng.random() < 0.2:
        return rng.choice([base.upper(), base.capitalize()])
    return base


def inject_duplicates(
    rng: random.Random,
    rows: list[dict[str, Any]],
    rate: float = 0.04,
) -> tuple[list[dict[str, Any]], int]:
    """Duplicate a random subset of rows (same PK and updated_at) to simulate messy dumps."""
    if not rows or rate <= 0:
        return list(rows), 0
    dup_count = max(1, round(len(rows) * rate))
    samples = [copy.deepcopy(rng.choice(rows)) for _ in range(dup_count)]
    combined = list(rows)
    for dup in samples:
        insert_idx = rng.randint(0, len(combined))
        combined.insert(insert_idx, dup)
    return combined, dup_count


def build_brokers(rng: random.Random, as_of: date, count: int = 12) -> list[dict[str, Any]]:
    """Build clean baseline sales brokers."""
    brokers: list[dict[str, Any]] = []
    for idx in range(1, count + 1):
        first = BROKER_FIRST_NAMES[(idx - 1) % len(BROKER_FIRST_NAMES)]
        last = BROKER_LAST_NAMES[(idx * 3 - 1) % len(BROKER_LAST_NAMES)]
        rate = Decimal(rng.randint(250, 600)) / Decimal("10000")
        brokers.append(
            {
                "broker_id": f"BRK-{idx:03d}",
                "broker_name": f"{first} {last}",
                "region": rng.choice(REGIONS),
                "commission_rate": f"{rate.quantize(RATE_UNIT):.4f}",
                "is_active": idx != count,  # Keep 1 inactive broker for realism
                "updated_at": iso_ts(as_of - timedelta(days=140), 9, idx),
            }
        )
    return brokers


def build_products(rng: random.Random, as_of: date) -> list[dict[str, Any]]:
    """Build clean baseline wholesale SKUs."""
    products: list[dict[str, Any]] = []
    for idx, (category, name, uom, base_price) in enumerate(PRODUCT_CATALOG, start=1):
        prefix = category.split()[0][:3].upper()
        products.append(
            {
                "product_id": f"PRD-{idx:03d}",
                "sku": f"SKU-{prefix}-{100 + idx}",
                "product_name": name,
                "category": category,
                "unit_of_measure": uom,
                "base_unit_price": money_str(Decimal(base_price)),
                "is_active": idx != len(PRODUCT_CATALOG),
                "updated_at": iso_ts(as_of - timedelta(days=140), 10, idx % 60),
            }
        )
    return products


def build_customers(
    rng: random.Random,
    brokers: list[dict[str, Any]],
    as_of: date,
    count: int = 65,
) -> list[dict[str, Any]]:
    """Build clean baseline wholesale buyer accounts."""
    active_broker_ids = [b["broker_id"] for b in brokers if b["is_active"]]
    customers: list[dict[str, Any]] = []
    used_names: set[str] = set()

    for idx in range(1, count + 1):
        while True:
            name = f"{rng.choice(CUSTOMER_PREFIXES)} {rng.choice(CUSTOMER_SUFFIXES)}"
            if name not in used_names:
                used_names.add(name)
                break

        risk = rng.choices(RISK_TIERS, weights=[0.55, 0.30, 0.15], k=1)[0]
        credit_k = rng.choice([25, 40, 50, 75, 100, 150, 250])
        terms = rng.choice(PAYMENT_TERMS)
        default_broker = None if rng.random() < 0.08 else rng.choice(active_broker_ids)
        city = None if rng.random() < 0.06 else rng.choice(CITIES)

        customers.append(
            {
                "customer_id": f"CUST-{idx:04d}",
                "default_broker_id": default_broker,
                "customer_name": name,
                "city": city,
                "segment": rng.choice(SEGMENTS),
                "payment_terms_days": terms,
                "credit_limit": money_str(Decimal(credit_k * 1000)),
                "risk_tier": risk,
                "updated_at": iso_ts(as_of - timedelta(days=138), 11, idx % 60),
            }
        )
    return customers


def _create_invoice_record(
    rng: random.Random,
    invoice_seq: int,
    customer: dict[str, Any],
    active_broker_ids: list[str],
    product: dict[str, Any],
    inv_date: date,
) -> tuple[dict[str, Any], Decimal]:
    """Construct one clean invoice row and return it with Decimal invoice_amount."""
    # Preserve NULL broker on ~10% of invoices for direct/house sales
    roll = rng.random()
    if roll < 0.10:
        broker_id = None
    elif roll < 0.15 or customer["default_broker_id"] is None:
        broker_id = rng.choice(active_broker_ids)
    else:
        broker_id = customer["default_broker_id"]

    due_date = inv_date + timedelta(days=int(customer["payment_terms_days"]))
    quantity = rng.randint(5, 120)
    discount_factor = Decimal(str(rng.uniform(0.90, 1.05)))
    unit_price = quantize_money(Decimal(product["base_unit_price"]) * discount_factor)
    invoice_amount = quantize_money(Decimal(quantity) * unit_price)

    invoice = {
        "invoice_id": f"INV-2026-{invoice_seq:04d}",
        "customer_id": customer["customer_id"],
        "broker_id": broker_id,
        "product_id": product["product_id"],
        "invoice_date": inv_date.isoformat(),
        "due_date": due_date.isoformat(),
        "quantity": quantity,
        "unit_price": money_str(unit_price),
        "invoice_amount": money_str(invoice_amount),
        "status": "issued",
        "updated_at": iso_ts(inv_date, rng.randint(9, 17), rng.randint(0, 59)),
    }
    return invoice, invoice_amount


def _emit_payment(
    rng: random.Random,
    payment_seq: int,
    invoice: dict[str, Any],
    pay_date: date,
    amount: Decimal,
    payment_status: str,
) -> dict[str, Any]:
    """Construct one payment JSON record linked to an invoice."""
    bank_ref = None if rng.random() < 0.12 else f"UTR{rng.randint(10000000, 99999999)}"
    customer_id = None if rng.random() < 0.05 else invoice["customer_id"]
    return {
        "payment_id": f"PAY-2026-{payment_seq:04d}",
        "invoice_id": invoice["invoice_id"],
        "customer_id": customer_id,
        "payment_date": pay_date.isoformat(),
        "amount_paid": money_str(amount),
        "payment_method": rng.choice(PAYMENT_METHODS),
        "payment_status": payment_status,
        "metadata": {
            "bank_ref": bank_ref,
            "currency": "USD",
            "source_channel": rng.choice(["erp_bank_feed", "manual_reconcile", "api_gateway"]),
        },
        "updated_at": iso_ts(pay_date, rng.randint(10, 19), rng.randint(0, 59)),
    }


def _emit_credit_note(
    rng: random.Random,
    cn_seq: int,
    invoice: dict[str, Any],
    credit_date: date,
    amount: Decimal,
    status: str,
) -> dict[str, Any]:
    """Construct one credit note JSON record linked to an invoice."""
    return {
        "credit_note_id": f"CN-2026-{cn_seq:04d}",
        "invoice_id": invoice["invoice_id"],
        "customer_id": invoice["customer_id"],
        "credit_date": credit_date.isoformat(),
        "credit_amount": money_str(amount),
        "reason": rng.choice(CREDIT_REASONS),
        "status": status,
        "updated_at": iso_ts(credit_date, rng.randint(11, 18), rng.randint(0, 59)),
    }


def _bounded_date(candidate: date, low: date, high: date) -> date:
    """Clamp a date cleanly within [low, high]."""
    return max(low, min(candidate, high))


def _simulate_invoice_activity(
    rng: random.Random,
    invoice: dict[str, Any],
    invoice_amount: Decimal,
    end_date: date,
    payment_seq_start: int,
    cn_seq_start: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Decimal, int, int]:
    """Generate consistent payments and credit notes for a single invoice."""
    inv_date = date.fromisoformat(invoice["invoice_date"])
    due_date = date.fromisoformat(invoice["due_date"])
    payments: list[dict[str, Any]] = []
    credit_notes: list[dict[str, Any]] = []
    pay_seq = payment_seq_start
    cn_seq = cn_seq_start

    # ~5% void invoices receive zero settled cash or approved credits
    if rng.random() < 0.05:
        invoice["status"] = "void"
        return payments, credit_notes, Decimal("0.00"), pay_seq, cn_seq

    approved_credit = Decimal("0.00")
    if rng.random() < 0.14:
        cn_seq += 1
        cn_date = _bounded_date(inv_date + timedelta(days=rng.randint(2, 20)), inv_date, end_date)
        cn_pct = Decimal(str(rng.uniform(0.05, 0.25)))
        cn_amount = max(Decimal("1.00"), quantize_money(invoice_amount * cn_pct))
        cn_amount = min(cn_amount, invoice_amount - Decimal("1.00"))
        cn_status = rng.choices(["approved", "pending", "cancelled"], weights=[0.85, 0.08, 0.07], k=1)[0]
        if cn_status == "approved":
            approved_credit = cn_amount
        credit_notes.append(_emit_credit_note(rng, cn_seq, invoice, cn_date, cn_amount, cn_status))

    net_billable = invoice_amount - approved_credit
    settled_total = Decimal("0.00")
    profile = rng.choices(
        ["paid_full", "paid_split", "partial", "unpaid"],
        weights=[0.44, 0.16, 0.22, 0.18],
        k=1,
    )[0]

    if profile == "paid_full":
        pay_seq += 1
        pay_date = _bounded_date(due_date + timedelta(days=rng.randint(-12, 18)), inv_date, end_date)
        payments.append(_emit_payment(rng, pay_seq, invoice, pay_date, net_billable, "settled"))
        settled_total = net_billable
    elif profile == "paid_split":
        ratio = Decimal(str(rng.uniform(0.35, 0.65)))
        part_1 = quantize_money(net_billable * ratio)
        part_2 = net_billable - part_1
        p1_date = _bounded_date(inv_date + timedelta(days=rng.randint(5, 25)), inv_date, end_date)
        p2_date = _bounded_date(due_date + timedelta(days=rng.randint(5, 45)), p1_date, end_date)
        pay_seq += 1
        payments.append(_emit_payment(rng, pay_seq, invoice, p1_date, part_1, "settled"))
        pay_seq += 1
        payments.append(_emit_payment(rng, pay_seq, invoice, p2_date, part_2, "settled"))
        settled_total = net_billable
    elif profile == "partial":
        ratio = Decimal(str(rng.uniform(0.25, 0.75)))
        part = quantize_money(net_billable * ratio)
        if part >= Decimal("1.00") and part < net_billable:
            p_date = _bounded_date(inv_date + timedelta(days=rng.randint(5, 40)), inv_date, end_date)
            pay_seq += 1
            payments.append(_emit_payment(rng, pay_seq, invoice, p_date, part, "settled"))
            settled_total = part

    # Occasionally inject a failed or pending attempt (must not affect settled_total)
    if profile in {"partial", "unpaid"} and rng.random() < 0.25:
        pay_seq += 1
        attempt_date = _bounded_date(inv_date + timedelta(days=rng.randint(10, 50)), inv_date, end_date)
        attempt_status = rng.choice(["failed", "pending"])
        attempt_amt = quantize_money(net_billable * Decimal("0.50"))
        payments.append(_emit_payment(rng, pay_seq, invoice, attempt_date, attempt_amt, attempt_status))

    remaining = net_billable - settled_total
    # Let ERP raw status match reality most of the time, but occasionally lag behind
    if remaining == Decimal("0.00"):
        invoice["status"] = "issued" if rng.random() < 0.08 else "paid"
    elif settled_total > Decimal("0.00"):
        invoice["status"] = "issued" if rng.random() < 0.20 else "partially_paid"
    elif due_date < end_date:
        invoice["status"] = "issued" if rng.random() < 0.25 else "overdue"
    else:
        invoice["status"] = "issued"

    return payments, credit_notes, remaining, pay_seq, cn_seq


def _apply_csv_messiness(
    rng: random.Random,
    brokers: list[dict[str, Any]],
    products: list[dict[str, Any]],
    customers: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Apply controlled string/casing noise and duplicate rows to clean entity lists."""
    noisy_brokers = []
    for row in brokers:
        item = copy.deepcopy(row)
        item["broker_name"] = messy_text(rng, item["broker_name"], prob=0.22)
        item["region"] = messy_text(rng, item["region"], prob=0.35)
        item["is_active"] = messy_bool_str(rng, bool(item["is_active"]))
        noisy_brokers.append(item)

    noisy_products = []
    for row in products:
        item = copy.deepcopy(row)
        item["category"] = messy_text(rng, item["category"], prob=0.25)
        item["unit_of_measure"] = messy_text(rng, item["unit_of_measure"], prob=0.25)
        item["is_active"] = messy_bool_str(rng, bool(item["is_active"]))
        noisy_products.append(item)

    noisy_customers = []
    for row in customers:
        item = copy.deepcopy(row)
        item["customer_name"] = messy_text(rng, item["customer_name"], prob=0.25)
        if item["city"]:
            item["city"] = messy_text(rng, item["city"], prob=0.30)
        item["segment"] = messy_text(rng, item["segment"], prob=0.25)
        item["risk_tier"] = messy_text(rng, item["risk_tier"], prob=0.35)
        noisy_customers.append(item)
    noisy_customers, _ = inject_duplicates(rng, noisy_customers, rate=0.05)

    noisy_invoices = []
    for row in invoices:
        item = copy.deepcopy(row)
        item["status"] = messy_text(rng, item["status"], prob=0.25)
        noisy_invoices.append(item)
    noisy_invoices, _ = inject_duplicates(rng, noisy_invoices, rate=0.04)

    return {
        "brokers": noisy_brokers,
        "products": noisy_products,
        "customers": noisy_customers,
        "invoices": noisy_invoices,
    }


def _apply_json_messiness(
    rng: random.Random,
    payments: list[dict[str, Any]],
    credit_notes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply controlled string noise and duplicate entries to JSON payloads."""
    noisy_payments = []
    for row in payments:
        item = copy.deepcopy(row)
        item["payment_method"] = messy_text(rng, item["payment_method"], prob=0.30)
        item["payment_status"] = messy_text(rng, item["payment_status"], prob=0.20)
        noisy_payments.append(item)
    noisy_payments, _ = inject_duplicates(rng, noisy_payments, rate=0.04)

    noisy_credits = []
    for row in credit_notes:
        item = copy.deepcopy(row)
        item["reason"] = messy_text(rng, item["reason"], prob=0.30)
        item["status"] = messy_text(rng, item["status"], prob=0.20)
        noisy_credits.append(item)

    return noisy_payments, noisy_credits


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    """Write rows to CSV using empty string for None values."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            serialized = {key: ("" if row.get(key) is None else row[key]) for key in fieldnames}
            writer.writerow(serialized)


def write_json(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write records cleanly to formatted JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=2)


def _write_batch(
    batch_dir: Path,
    csv_tables: dict[str, list[dict[str, Any]]],
    payments: list[dict[str, Any]],
    credit_notes: list[dict[str, Any]],
) -> dict[str, int]:
    """Write all 6 raw batch files and return row counts per dataset."""
    counts: dict[str, int] = {}
    for table_name, fieldnames in CSV_SCHEMAS.items():
        rows = csv_tables[table_name]
        write_csv(batch_dir / f"{table_name}.csv", fieldnames, rows)
        counts[f"{table_name}.csv"] = len(rows)

    write_json(batch_dir / "payments.json", payments)
    counts["payments.json"] = len(payments)

    write_json(batch_dir / "credit_notes.json", credit_notes)
    counts["credit_notes.json"] = len(credit_notes)
    return counts


def _build_batch_2(
    rng: random.Random,
    batch_2_date: date,
    brokers: list[dict[str, Any]],
    products: list[dict[str, Any]],
    customers: list[dict[str, Any]],
    open_invoices: list[tuple[dict[str, Any], Decimal]],
    next_inv_seq: int,
    next_pay_seq: int,
    next_cn_seq: int,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build Batch 2 incremental drop with SCD Type 2 mutations and late-arriving activity."""
    ts_morning = iso_ts(batch_2_date, 9, 30)
    active_broker_ids = [b["broker_id"] for b in brokers if b["is_active"]]

    # 1. Broker SCD2 mutations + 1 newly onboarded broker
    updated_brokers: list[dict[str, Any]] = []
    for broker in brokers[:2]:
        mutated = copy.deepcopy(broker)
        new_rate = Decimal(mutated["commission_rate"]) + Decimal("0.0050")
        mutated["commission_rate"] = f"{new_rate.quantize(RATE_UNIT):.4f}"
        mutated["updated_at"] = ts_morning
        updated_brokers.append(mutated)
    new_broker = {
        "broker_id": f"BRK-{len(brokers) + 1:03d}",
        "broker_name": "Tarun Malhotra",
        "region": "West",
        "commission_rate": "0.0425",
        "is_active": True,
        "updated_at": ts_morning,
    }
    updated_brokers.append(new_broker)
    active_broker_ids.append(new_broker["broker_id"])

    # 2. Product price updates + 1 new SKU
    updated_products: list[dict[str, Any]] = []
    for product in products[:2]:
        mutated = copy.deepcopy(product)
        mutated["base_unit_price"] = money_str(Decimal(mutated["base_unit_price"]) * Decimal("1.04"))
        mutated["updated_at"] = ts_morning
        updated_products.append(mutated)
    updated_products.append(
        {
            "product_id": f"PRD-{len(products) + 1:03d}",
            "sku": f"SKU-IND-{100 + len(products) + 1}",
            "product_name": "Heavy Duty Pallet Corner Guard",
            "category": "Industrial Packaging",
            "unit_of_measure": "carton",
            "base_unit_price": "52.00",
            "is_active": True,
            "updated_at": ts_morning,
        }
    )

    # 3. Customer SCD2 mutations (credit_limit / risk_tier / payment_terms_days) + 3 new accounts
    updated_customers: list[dict[str, Any]] = []
    for idx, cust in enumerate(customers[:5]):
        mutated = copy.deepcopy(cust)
        if idx % 2 == 0:
            mutated["credit_limit"] = money_str(Decimal(mutated["credit_limit"]) + Decimal("25000.00"))
            mutated["risk_tier"] = "Low"
            mutated["payment_terms_days"] = 60
        else:
            mutated["credit_limit"] = money_str(max(Decimal("15000.00"), Decimal(mutated["credit_limit"]) - Decimal("15000.00")))
            mutated["risk_tier"] = "High"
            mutated["payment_terms_days"] = 30
        mutated["updated_at"] = ts_morning
        updated_customers.append(mutated)
        # Update in-memory reference so new Batch 2 invoices use updated terms
        customers[idx] = mutated

    for offset in range(1, 4):
        cust_num = len(customers) + offset
        updated_customers.append(
            {
                "customer_id": f"CUST-{cust_num:04d}",
                "default_broker_id": rng.choice(active_broker_ids),
                "customer_name": f"Meridian {rng.choice(CUSTOMER_SUFFIXES)}",
                "city": rng.choice(CITIES),
                "segment": rng.choice(SEGMENTS),
                "payment_terms_days": rng.choice(PAYMENT_TERMS),
                "credit_limit": "75000.00",
                "risk_tier": "Medium",
                "updated_at": ts_morning,
            }
        )

    # 4. New Batch 2 invoices + payments
    new_invoices: list[dict[str, Any]] = []
    new_payments: list[dict[str, Any]] = []
    new_credit_notes: list[dict[str, Any]] = []
    inv_seq = next_inv_seq
    pay_seq = next_pay_seq
    cn_seq = next_cn_seq

    all_customers = customers + updated_customers[-3:]
    for _ in range(18):
        inv_seq += 1
        cust = rng.choice(all_customers)
        prod = rng.choice(products)
        inv, inv_amt = _create_invoice_record(rng, inv_seq, cust, active_broker_ids, prod, batch_2_date)
        # Same-day partial or full settlement on a few Batch 2 invoices
        if rng.random() < 0.35:
            pay_seq += 1
            pay_amt = inv_amt if rng.random() < 0.5 else quantize_money(inv_amt * Decimal("0.40"))
            new_payments.append(_emit_payment(rng, pay_seq, inv, batch_2_date, pay_amt, "settled"))
            inv["status"] = "paid" if pay_amt == inv_amt else "partially_paid"
        new_invoices.append(inv)

    # 5. Late-arriving payments and credit notes settling open Batch 1 invoices
    rng.shuffle(open_invoices)
    for inv, remaining in open_invoices[:15]:
        if remaining < Decimal("2.00"):
            continue
        if len(new_credit_notes) < 3 and remaining >= Decimal("10.00"):
            cn_seq += 1
            cn_amt = quantize_money(remaining * Decimal("0.20"))
            new_credit_notes.append(_emit_credit_note(rng, cn_seq, inv, batch_2_date, cn_amt, "approved"))
            remaining -= cn_amt

        if remaining >= Decimal("1.00"):
            pay_seq += 1
            pay_amt = remaining if rng.random() < 0.6 else quantize_money(remaining * Decimal("0.50"))
            new_payments.append(_emit_payment(rng, pay_seq, inv, batch_2_date, pay_amt, "settled"))
            updated_inv = copy.deepcopy(inv)
            updated_inv["status"] = "paid" if pay_amt == remaining else "partially_paid"
            updated_inv["updated_at"] = iso_ts(batch_2_date, 17, rng.randint(0, 59))
            new_invoices.append(updated_inv)

    noisy_csv = _apply_csv_messiness(
        rng,
        updated_brokers,
        updated_products,
        updated_customers,
        new_invoices,
    )
    noisy_payments, noisy_credits = _apply_json_messiness(rng, new_payments, new_credit_notes)
    return noisy_csv, noisy_payments, noisy_credits


def generate_all(output_root: Path, seed: int = 42, as_of: date = date(2026, 11, 25)) -> dict[str, dict[str, int]]:
    """Generate Batch 1 (backfill) and Batch 2 (incremental + SCD2) under output_root."""
    logger.info(
        "Generating synthetic ERP batches (seed=%d, as_of=%s) -> %s",
        seed,
        as_of.isoformat(),
        output_root,
    )
    rng = random.Random(seed)
    batch_1_date = as_of - timedelta(days=1)
    history_start = batch_1_date - timedelta(days=135)

    brokers = build_brokers(rng, batch_1_date)
    products = build_products(rng, batch_1_date)
    customers = build_customers(rng, brokers, batch_1_date)

    active_broker_ids = [b["broker_id"] for b in brokers if b["is_active"]]
    active_products = [p for p in products if p["is_active"]]

    invoices: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []
    credit_notes: list[dict[str, Any]] = []
    open_invoices: list[tuple[dict[str, Any], Decimal]] = []

    pay_seq = 0
    cn_seq = 0
    invoice_count = 400
    for inv_seq in range(1, invoice_count + 1):
        cust = rng.choice(customers)
        prod = rng.choice(active_products)
        inv_date = history_start + timedelta(days=rng.randint(0, 135))
        inv, inv_amt = _create_invoice_record(rng, inv_seq, cust, active_broker_ids, prod, inv_date)

        inv_payments, inv_credits, remaining, pay_seq, cn_seq = _simulate_invoice_activity(
            rng, inv, inv_amt, batch_1_date, pay_seq, cn_seq
        )
        invoices.append(inv)
        payments.extend(inv_payments)
        credit_notes.extend(inv_credits)
        if inv["status"] != "void" and remaining > Decimal("0.00"):
            open_invoices.append((inv, remaining))

    b1_csv = _apply_csv_messiness(rng, brokers, products, customers, invoices)
    b1_payments, b1_credits = _apply_json_messiness(rng, payments, credit_notes)
    b1_counts = _write_batch(output_root / batch_1_date.isoformat(), b1_csv, b1_payments, b1_credits)

    b2_csv, b2_payments, b2_credits = _build_batch_2(
        rng, as_of, brokers, products, customers, open_invoices, invoice_count, pay_seq, cn_seq
    )
    b2_counts = _write_batch(output_root / as_of.isoformat(), b2_csv, b2_payments, b2_credits)
    logger.info(
        "Generated batches %s (%d files) and %s (%d files)",
        batch_1_date.isoformat(),
        len(b1_counts),
        as_of.isoformat(),
        len(b2_counts),
    )

    return {
        batch_1_date.isoformat(): b1_counts,
        as_of.isoformat(): b2_counts,
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for the synthetic data generator."""
    parser = argparse.ArgumentParser(description="Generate synthetic messy B2B ERP raw data for LedgerFlow.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory where dated raw batch folders are written (default: data/raw).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible generation (default: 42).",
    )
    parser.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=date(2026, 11, 25),
        help="Batch 2 date in YYYY-MM-DD format; Batch 1 is as-of minus 1 day (default: 2026-11-25).",
    )
    return parser.parse_args()


def main() -> None:
    """Run synthetic data generation and print a batch summary."""
    args = parse_args()
    summary = generate_all(output_root=args.output_dir, seed=args.seed, as_of=args.as_of)
    for batch_name, counts in summary.items():
        print(f"\nBatch {batch_name} -> {args.output_dir / batch_name}")
        for filename, row_count in counts.items():
            print(f"  {filename:<18} {row_count:>5} rows")


if __name__ == "__main__":
    main()
