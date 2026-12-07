{% snapshot snap_customers %}

{{
    config(
        target_schema='snapshots',
        unique_key='customer_id',
        strategy='check',
        check_cols=['credit_limit', 'risk_tier', 'payment_terms_days']
    )
}}

SELECT
    customer_id,
    default_broker_id,
    customer_name,
    city,
    segment,
    payment_terms_days,
    credit_limit,
    risk_tier,
    updated_at
FROM {{ ref('stg_customers') }}

{% endsnapshot %}
