SELECT
    product_id,
    sku,
    product_name,
    category,
    unit_of_measure,
    base_unit_price,
    is_active,
    updated_at
FROM {{ ref('stg_products') }}
