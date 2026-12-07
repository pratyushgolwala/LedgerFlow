WITH ranked AS (
    SELECT
        TRIM(payment_id)                                   AS payment_id,
        TRIM(invoice_id)                                   AS invoice_id,
        NULLIF(TRIM(customer_id), '')                      AS customer_id,
        payment_date::DATE                                 AS payment_date,
        amount_paid::NUMERIC(12, 2)                        AS amount_paid,
        LOWER(TRIM(payment_method))                        AS payment_method,
        LOWER(TRIM(payment_status))                        AS payment_status,
        NULLIF(TRIM(metadata ->> 'bank_ref'), '')          AS bank_ref,
        UPPER(NULLIF(TRIM(metadata ->> 'currency'), ''))   AS currency,
        LOWER(NULLIF(TRIM(metadata ->> 'source_channel'), '')) AS source_channel,
        updated_at::TIMESTAMPTZ                            AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(payment_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'payments') }}
)

SELECT
    payment_id,
    invoice_id,
    customer_id,
    payment_date,
    amount_paid,
    payment_method,
    payment_status,
    bank_ref,
    currency,
    source_channel,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
