-- =============================================================================
-- Custom Test: warn_order_payment_anomalies
-- Severity: warn (软告警明细检出)
-- Purpose:
--   检出“既有商品项又有支付记录”但订单金额与支付金额差额超过 1.00 BRL 的全部明细订单
--   （真实 Olist 数据集中共 249 笔：232 笔支付高于商品+运费，17 笔低于商品+运费），
--   在 CI 中以 WARN 暴露审计明细而不误阻断正常发版。
-- =============================================================================

{{ config(severity='warn') }}

select
    order_id,
    order_purchase_date,
    order_status,
    items_gross_amount,
    payment_total_amount,
    amount_diff,
    reconciliation_bucket
from {{ ref('dws_order_payment_reconciliation') }}
where
    has_items = true
    and has_payments = true
    and abs_amount_diff > 1.00
