WITH ranked AS (
    SELECT
        TRIM(invoice_id)                         AS invoice_id,
        TRIM(customer_id)                        AS customer_id,
        NULLIF(TRIM(broker_id), '')              AS broker_id,
        TRIM(product_id)                         AS product_id,
        invoice_date::DATE                       AS invoice_date,
        due_date::DATE                           AS due_date,
        quantity::INTEGER                        AS quantity,
        unit_price::NUMERIC(12, 2)               AS unit_price,
        invoice_amount::NUMERIC(12, 2)           AS invoice_amount,
        LOWER(TRIM(status))                      AS erp_status,
        updated_at::TIMESTAMPTZ                  AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(invoice_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'invoices') }}
)

SELECT
    invoice_id,
    customer_id,
    broker_id,
    product_id,
    invoice_date,
    due_date,
    quantity,
    unit_price,
    invoice_amount,
    erp_status,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
