-- =============================================================================
-- Custom Test: assert_syn_search_gmv_bounded
-- Severity: error
-- Purpose:
--   验证搜索归因 GMV 与订单量的两项核心守恒与边界约束：
--   1. 按日口径下，任何一天的 search_attributed_gmv <= total_site_gmv 且
--      search_attributed_order_count <= total_site_valid_orders（无跨日失真或重复归因）；
--   2. 跨层守恒：DWD 归因总 GMV == DWS 日汇总归因总 GMV == ADS 品类差距表归因总 GMV（差额 = 0.00 BRL）。
-- =============================================================================

with daily_bound_violations as (
    select
        'daily_bound_violation' as check_name,
        cast(biz_date as varchar) as detail,
        cast(search_attributed_gmv as decimal(14, 2)) as actual_val,
        cast(total_site_gmv as decimal(14, 2)) as bound_val
    from {{ ref('dws_syn_search_funnel_daily') }}
    where
        search_attributed_gmv > total_site_gmv
        or search_attributed_order_count > total_site_valid_orders
),

dwd_sum as (
    select cast(sum(gross_item_amount) as decimal(14, 2)) as gmv
    from {{ ref('dwd_syn_search_order_attribution') }}
),

dws_sum as (
    select cast(sum(search_attributed_gmv) as decimal(14, 2)) as gmv
    from {{ ref('dws_syn_search_funnel_daily') }}
),

ads_sum as (
    select cast(sum(search_attributed_gmv) as decimal(14, 2)) as gmv
    from {{ ref('ads_syn_search_category_gap') }}
),

conservation_violations as (
    select
        'dws_vs_dwd_search_gmv' as check_name,
        'global' as detail,
        dws_sum.gmv as actual_val,
        dwd_sum.gmv as bound_val
    from dws_sum, dwd_sum
    where dws_sum.gmv != dwd_sum.gmv
    union all
    select
        'ads_vs_dwd_search_gmv' as check_name,
        'global' as detail,
        ads_sum.gmv as actual_val,
        dwd_sum.gmv as bound_val
    from ads_sum, dwd_sum
    where ads_sum.gmv != dwd_sum.gmv
)

select * from daily_bound_violations
union all
select * from conservation_violations
