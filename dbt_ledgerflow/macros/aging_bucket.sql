{% macro aging_bucket(days_overdue_col, open_balance_col, status_col) -%}
CASE
    WHEN {{ status_col }} = 'void' THEN 'void'
    WHEN {{ open_balance_col }} <= 0 THEN 'paid'
    WHEN {{ days_overdue_col }} <= 0 THEN 'current'
    WHEN {{ days_overdue_col }} BETWEEN 1 AND 30 THEN '0-30'
    WHEN {{ days_overdue_col }} BETWEEN 31 AND 60 THEN '31-60'
    WHEN {{ days_overdue_col }} BETWEEN 61 AND 90 THEN '61-90'
    ELSE '90+'
END
{%- endmacro %}
