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
    dbt_valid_from AS effective_from
FROM {{ ref('snap_customers') }}
WHERE dbt_valid_to IS NULL
