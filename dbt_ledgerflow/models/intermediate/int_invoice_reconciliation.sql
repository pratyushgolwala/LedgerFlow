WITH payment_summary AS (
    SELECT
        invoice_id,
        COALESCE(SUM(amount_paid) FILTER (WHERE payment_status = 'settled'), 0)::NUMERIC(12, 2) AS total_paid,
        COUNT(*) FILTER (WHERE payment_status = 'settled')                                      AS settled_payment_count,
        MAX(payment_date) FILTER (WHERE payment_status = 'settled')                             AS last_payment_date,
        MAX(updated_at)                                                                         AS last_payment_updated_at
    FROM {{ ref('stg_payments') }}
    GROUP BY invoice_id
),

credit_summary AS (
    SELECT
        invoice_id,
        COALESCE(SUM(credit_amount) FILTER (WHERE credit_status = 'approved'), 0)::NUMERIC(12, 2) AS total_credited,
        COUNT(*) FILTER (WHERE credit_status = 'approved')                                        AS approved_credit_count,
        MAX(updated_at)                                                                           AS last_credit_updated_at
    FROM {{ ref('stg_credit_notes') }}
    GROUP BY invoice_id
),

reconciled AS (
    SELECT
        inv.invoice_id,
        inv.customer_id,
        inv.broker_id,
        inv.product_id,
        inv.invoice_date,
        inv.due_date,
        inv.quantity,
        inv.unit_price,
        inv.invoice_amount,
        inv.erp_status,
        inv.updated_at,
        inv._batch_id,
        COALESCE(ps.total_paid, 0)::NUMERIC(12, 2)     AS total_paid,
        COALESCE(ps.settled_payment_count, 0)          AS settled_payment_count,
        ps.last_payment_date,
        COALESCE(cs.total_credited, 0)::NUMERIC(12, 2) AS total_credited,
        COALESCE(cs.approved_credit_count, 0)          AS approved_credit_count,
        GREATEST(
            inv.updated_at,
            COALESCE(ps.last_payment_updated_at, inv.updated_at),
            COALESCE(cs.last_credit_updated_at, inv.updated_at)
        ) AS last_activity_at,
        CASE
            WHEN inv.erp_status = 'void' THEN 0::NUMERIC(12, 2)
            ELSE (inv.invoice_amount - COALESCE(ps.total_paid, 0) - COALESCE(cs.total_credited, 0))::NUMERIC(12, 2)
        END AS open_balance
    FROM {{ ref('stg_invoices') }} AS inv
    LEFT JOIN payment_summary AS ps ON inv.invoice_id = ps.invoice_id
    LEFT JOIN credit_summary AS cs ON inv.invoice_id = cs.invoice_id
),

with_overdue AS (
    SELECT
        *,
        CASE
            WHEN erp_status = 'void' OR open_balance <= 0 THEN 0
            WHEN DATE '{{ var("as_of_date") }}' > due_date
                THEN (DATE '{{ var("as_of_date") }}' - due_date)
            ELSE 0
        END AS days_overdue
    FROM reconciled
)

SELECT
    *,
    {{ aging_bucket('days_overdue', 'open_balance', 'erp_status') }} AS aging_bucket
FROM with_overdue
