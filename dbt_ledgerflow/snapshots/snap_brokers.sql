{% snapshot snap_brokers %}

{{
    config(
        target_schema='snapshots',
        unique_key='broker_id',
        strategy='check',
        check_cols=['commission_rate', 'region', 'is_active']
    )
}}

SELECT
    broker_id,
    broker_name,
    region,
    commission_rate,
    is_active,
    updated_at
FROM {{ ref('stg_brokers') }}

{% endsnapshot %}
