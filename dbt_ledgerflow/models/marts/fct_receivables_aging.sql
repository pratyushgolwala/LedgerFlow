SELECT
    MD5(
        CONCAT_WS(
            '|',
            DATE '{{ var("as_of_date") }}'::TEXT,
            customer_id,
            COALESCE(broker_id, 'DIRECT'),
            aging_bucket
        )
    ) AS aging_sk,
    DATE '{{ var("as_of_date") }}' AS as_of_date,
    customer_id,
    broker_id,
    aging_bucket,
    COUNT(*)                                                                               AS invoice_count,
    SUM(invoice_amount)::NUMERIC(12, 2)                                                    AS invoiced_amount,
    SUM(total_paid)::NUMERIC(12, 2)                                                        AS collected_amount,
    SUM(total_credited)::NUMERIC(12, 2)                                                    AS credited_amount,
    SUM(open_balance)::NUMERIC(12, 2)                                                      AS open_balance,
    SUM(CASE WHEN is_overdue THEN open_balance ELSE 0 END)::NUMERIC(12, 2)                 AS overdue_balance,
    COALESCE(ROUND(AVG(CASE WHEN open_balance > 0 THEN days_overdue END), 1), 0)::NUMERIC(6, 1) AS avg_days_overdue
FROM {{ ref('fct_invoices') }}
WHERE erp_status <> 'void'
GROUP BY
    customer_id,
    broker_id,
    aging_bucket
