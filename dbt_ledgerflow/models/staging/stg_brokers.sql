WITH ranked AS (
    SELECT
        TRIM(broker_id)                          AS broker_id,
        INITCAP(TRIM(broker_name))               AS broker_name,
        INITCAP(TRIM(region))                    AS region,
        commission_rate::NUMERIC(6, 4)           AS commission_rate,
        LOWER(TRIM(is_active))::BOOLEAN          AS is_active,
        updated_at::TIMESTAMPTZ                  AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(broker_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'brokers') }}
)

SELECT
    broker_id,
    broker_name,
    region,
    commission_rate,
    is_active,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
