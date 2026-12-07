{{
    config(
        materialized='incremental',
        unique_key='invoice_id',
        incremental_strategy='delete+insert'
    )
}}

SELECT
    invoice_id,
    customer_id,
    broker_id,
    product_id,
    invoice_date,
    due_date,
    quantity,
    unit_price,
    invoice_amount,
    total_paid,
    settled_payment_count,
    last_payment_date,
    total_credited,
    approved_credit_count,
    open_balance,
    days_overdue,
    aging_bucket,
    (days_overdue > 0 AND open_balance > 0) AS is_overdue,
    (broker_id IS NULL)                      AS is_direct_sale,
    erp_status,
    updated_at,
    last_activity_at,
    _batch_id
FROM {{ ref('int_invoice_reconciliation') }}
{% if is_incremental() %}
WHERE last_activity_at >= (SELECT MAX(last_activity_at) FROM {{ this }})
{% endif %}
