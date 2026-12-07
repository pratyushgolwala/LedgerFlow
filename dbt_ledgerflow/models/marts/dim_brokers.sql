SELECT
    broker_id,
    broker_name,
    region,
    commission_rate,
    is_active,
    updated_at,
    dbt_valid_from AS effective_from
FROM {{ ref('snap_brokers') }}
WHERE dbt_valid_to IS NULL
