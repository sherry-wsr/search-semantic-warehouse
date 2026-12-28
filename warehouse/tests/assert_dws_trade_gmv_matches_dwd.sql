-- =============================================================================
-- Custom Test: assert_dws_trade_gmv_matches_dwd
-- Severity: error (跨层金额守恒硬门禁)
-- Purpose:
--   验证 DWD → DWS → ADS 三层有效 GMV 严格守恒（差额必须为 0.00 BRL）：
--   1. SUM(dws_trade_daily.gmv) == SUM(dwd_order_items.gross_item_amount where valid status)
--   2. SUM(ads_category_topn.gmv) == SUM(dws_trade_daily.gmv)
--   3. SUM(ads_regional_sales.gmv) == SUM(dws_trade_daily.gmv)
--   防止多表关联扇出、增量漏分区或品类/客户维表内连接丢数导致指标漂移。
-- =============================================================================

with dwd_gmv as (
    select cast(sum(gross_item_amount) as decimal(14, 2)) as total_gmv
    from {{ ref('dwd_order_items') }}
    where order_status not in ('canceled', 'unavailable')
),

dws_gmv as (
    select cast(sum(gmv) as decimal(14, 2)) as total_gmv
    from {{ ref('dws_trade_daily') }}
),

ads_cat_gmv as (
    select cast(sum(gmv) as decimal(14, 2)) as total_gmv
    from {{ ref('ads_category_topn') }}
),

ads_reg_gmv as (
    select cast(sum(gmv) as decimal(14, 2)) as total_gmv
    from {{ ref('ads_regional_sales') }}
),

checks as (
    select
        'dws_trade_daily_vs_dwd' as check_name,
        dws_gmv.total_gmv as actual_gmv,
        dwd_gmv.total_gmv as expected_gmv
    from dws_gmv, dwd_gmv
    union all
    select
        'ads_category_topn_vs_dws' as check_name,
        ads_cat_gmv.total_gmv as actual_gmv,
        dws_gmv.total_gmv as expected_gmv
    from ads_cat_gmv, dws_gmv
    union all
    select
        'ads_regional_sales_vs_dws' as check_name,
        ads_reg_gmv.total_gmv as actual_gmv,
        dws_gmv.total_gmv as expected_gmv
    from ads_reg_gmv, dws_gmv
)

select
    check_name,
    actual_gmv,
    expected_gmv,
    actual_gmv - expected_gmv as gmv_diff
from checks
where actual_gmv != expected_gmv
