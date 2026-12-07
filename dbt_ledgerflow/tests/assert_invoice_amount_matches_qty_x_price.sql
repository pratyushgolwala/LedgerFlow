SELECT
    invoice_id,
    quantity,
    unit_price,
    invoice_amount
FROM {{ ref('fct_invoices') }}
WHERE invoice_amount <> ROUND(quantity * unit_price, 2)
