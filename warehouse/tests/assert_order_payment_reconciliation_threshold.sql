-- =============================================================================
-- Custom Test: assert_order_payment_reconciliation_threshold
-- Severity: error (硬阻断门禁)
-- Purpose:
--   在“既有商品项又有支付记录”的订单集合内，校验：
--   1. 订单金额与支付金额精确一致率 (abs_amount_diff <= 0.01 BRL) >= 99.0%；
--   2. 显著差异订单占比 (abs_amount_diff > 1.00 BRL) <= 0.5%。
--   若数据管道出现重复加载或金额丢失导致差异率突破阈值，CI 将直接阻断。
-- =============================================================================

with stats as (
    select
        count(*) as both_present_orders,
        sum(case when is_reconciled then 1 else 0 END) as reconciled_orders,
        sum(case when abs_amount_diff > 1.00 then 1 else 0 end) as over_1brl_diff_orders
    from {{ ref('dws_order_payment_reconciliation') }}
    where has_items = true and has_payments = true
)

select
    both_present_orders,
    reconciled_orders,
    over_1brl_diff_orders,
    round(cast(reconciled_orders as double) / nullif(both_present_orders, 0), 6) as exact_match_rate,
    round(cast(over_1brl_diff_orders as double) / nullif(both_present_orders, 0), 6) as severe_diff_rate
from stats
where
    cast(reconciled_orders as double) / nullif(both_present_orders, 0) < 0.990
    or cast(over_1brl_diff_orders as double) / nullif(both_present_orders, 0) > 0.005
