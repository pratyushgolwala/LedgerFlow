WITH ranked AS (
    SELECT
        TRIM(customer_id)                        AS customer_id,
        NULLIF(TRIM(default_broker_id), '')      AS default_broker_id,
        INITCAP(TRIM(customer_name))             AS customer_name,
        INITCAP(NULLIF(TRIM(city), ''))          AS city,
        INITCAP(TRIM(segment))                   AS segment,
        payment_terms_days::INTEGER              AS payment_terms_days,
        credit_limit::NUMERIC(12, 2)             AS credit_limit,
        LOWER(TRIM(risk_tier))                   AS risk_tier,
        updated_at::TIMESTAMPTZ                  AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(customer_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'customers') }}
)

SELECT
    customer_id,
    default_broker_id,
    customer_name,
    city,
    segment,
    payment_terms_days,
    credit_limit,
    risk_tier,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
