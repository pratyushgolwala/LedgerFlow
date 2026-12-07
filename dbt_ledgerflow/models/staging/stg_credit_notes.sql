WITH ranked AS (
    SELECT
        TRIM(credit_note_id)                     AS credit_note_id,
        TRIM(invoice_id)                         AS invoice_id,
        TRIM(customer_id)                        AS customer_id,
        credit_date::DATE                        AS credit_date,
        credit_amount::NUMERIC(12, 2)            AS credit_amount,
        LOWER(TRIM(reason))                      AS reason,
        LOWER(TRIM(status))                      AS credit_status,
        updated_at::TIMESTAMPTZ                  AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(credit_note_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'credit_notes') }}
)

SELECT
    credit_note_id,
    invoice_id,
    customer_id,
    credit_date,
    credit_amount,
    reason,
    credit_status,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
