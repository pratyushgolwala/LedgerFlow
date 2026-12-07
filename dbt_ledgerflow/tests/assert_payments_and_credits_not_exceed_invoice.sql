SELECT
    invoice_id,
    invoice_amount,
    total_paid,
    total_credited
FROM {{ ref('fct_invoices') }}
WHERE erp_status <> 'void'
  AND (total_paid + total_credited) > invoice_amount
