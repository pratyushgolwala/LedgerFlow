SELECT
    invoice_id,
    total_paid,
    total_credited,
    open_balance
FROM {{ ref('fct_invoices') }}
WHERE erp_status = 'void'
  AND (total_paid <> 0 OR total_credited <> 0 OR open_balance <> 0)
