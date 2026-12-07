#!/usr/bin/env bash
set -euo pipefail

# Generate deterministic synthetic raw batches (2026-11-24 backfill + 2026-11-25 delta)
python -m ingestion.generate_data

# Replay Batch 1 -> snapshot -> Batch 2 -> snapshot -> models -> tests
# so SCD Type 2 snapshots capture both historical versions cleanly.
python -m ingestion.load_raw --batch 2026-11-24
(cd dbt_ledgerflow && dbt snapshot --profiles-dir .)

python -m ingestion.load_raw --batch 2026-11-25
(cd dbt_ledgerflow && dbt snapshot --profiles-dir . && dbt run --profiles-dir . && dbt test --profiles-dir .)
