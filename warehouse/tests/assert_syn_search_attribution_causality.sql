-- =============================================================================
-- Custom Test: assert_syn_search_attribution_causality
-- Severity: error
-- Purpose:
--   验证跨域归因严格满足因果时序与 24 小时归因窗口约束：
--   1. search_ts <= click_ts <= order_purchase_ts（搜索与点击必须发生在下单之前）；
--   2. click_to_order_minutes 必须落在 [0, 1440] 分钟内（严格 24 小时归因窗口）。
-- =============================================================================

select
    order_item_sk,
    search_id,
    click_id,
    search_ts,
    click_ts,
    order_purchase_ts,
    click_to_order_minutes
from {{ ref('dwd_syn_search_order_attribution') }}
where
    search_ts > click_ts
    or click_ts > order_purchase_ts
    or click_to_order_minutes < 0
    or click_to_order_minutes > 1440
