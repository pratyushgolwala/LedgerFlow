WITH ranked AS (
    SELECT
        TRIM(product_id)                         AS product_id,
        UPPER(TRIM(sku))                         AS sku,
        TRIM(product_name)                       AS product_name,
        INITCAP(TRIM(category))                  AS category,
        LOWER(TRIM(unit_of_measure))             AS unit_of_measure,
        base_unit_price::NUMERIC(12, 2)          AS base_unit_price,
        LOWER(TRIM(is_active))::BOOLEAN          AS is_active,
        updated_at::TIMESTAMPTZ                  AS updated_at,
        _batch_id,
        _loaded_at,
        ROW_NUMBER() OVER (
            PARTITION BY TRIM(product_id)
            ORDER BY updated_at::TIMESTAMPTZ DESC, _loaded_at DESC
        ) AS row_num
    FROM {{ source('raw', 'products') }}
)

SELECT
    product_id,
    sku,
    product_name,
    category,
    unit_of_measure,
    base_unit_price,
    is_active,
    updated_at,
    _batch_id,
    _loaded_at
FROM ranked
WHERE row_num = 1
