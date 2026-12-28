-- =============================================================================
-- Model: ads_syn_search_funnel_monthly
-- Layer: ADS (ads schema) — [SYNTHETIC SEARCH x REAL OLIST] 搜索漏斗与跨域归因月度宽表
-- Grain: 1 row per year_month (YYYY-MM)
-- Primary Key: year_month
-- Partition / Incremental Key: 全量重算（26 行月度趋势表）
-- Purpose:
--   面向管理层与阶段 4 语义层 NL2SQL，提供月度搜索渗透率、点击率 (CTR)、零结果率、
--   无点击率、搜索转化率 (CVR) 及搜索贡献 GMV 占比趋势。
-- =============================================================================

with daily as (
    select
        d.year_month,
        f.*
    from {{ ref('dws_syn_search_funnel_daily') }} as f
    inner join {{ ref('dim_date') }} as d
        on f.date_key = d.date_key
),

-- 月度自然人去重搜索用户数（不可直接对日度 searching_customer_count 求和，需回源 DWD 去重）
monthly_users as (
    select
        d.year_month,
        count(distinct r.customer_unique_id) as monthly_searching_customers
    from {{ ref('dwd_syn_search_requests') }} as r
    inner join {{ ref('dim_date') }} as d
        on r.search_date_key = d.date_key
    group by 1
),

monthly_agg as (
    select
        year_month,
        sum(search_request_count) as search_request_count,
        sum(search_session_count) as search_session_count,
        sum(zero_result_request_count) as zero_result_request_count,
        sum(has_result_request_count) as has_result_request_count,
        sum(clicked_request_count) as clicked_request_count,
        sum(no_click_with_results_count) as no_click_with_results_count,
        sum(unclicked_request_count) as unclicked_request_count,
        sum(total_impressions) as total_impressions,
        sum(total_clicks) as total_clicks,
        sum(converting_search_count) as converting_search_count,
        sum(total_site_valid_orders) as total_site_valid_orders,
        cast(sum(total_site_gmv) as decimal(14, 2)) as total_site_gmv,
        sum(search_attributed_order_count) as search_attributed_order_count,
        cast(sum(search_attributed_gmv) as decimal(14, 2)) as search_attributed_gmv
    from daily
    group by 1
)

select
    m.year_month,
    m.search_request_count,
    m.search_session_count,
    coalesce(u.monthly_searching_customers, 0) as searching_customer_count,

    -- 搜索漏斗核心比率
    round(cast(m.zero_result_request_count as double) / nullif(m.search_request_count, 0), 4) as zero_result_rate,
    round(cast(m.clicked_request_count as double) / nullif(m.search_request_count, 0), 4) as search_ctr,
    round(cast(m.no_click_with_results_count as double) / nullif(m.has_result_request_count, 0), 4) as no_click_rate_with_results,
    round(cast(m.unclicked_request_count as double) / nullif(m.search_request_count, 0), 4) as overall_unclicked_rate,
    round(cast(m.total_clicks as double) / nullif(m.total_impressions, 0), 4) as impression_ctr,
    round(cast(m.converting_search_count as double) / nullif(m.search_request_count, 0), 4) as search_cvr,
    round(cast(m.converting_search_count as double) / nullif(m.clicked_request_count, 0), 4) as click_to_order_cvr,

    -- 跨域渗透与 GMV 贡献
    m.total_site_valid_orders,
    m.search_attributed_order_count,
    round(cast(m.search_attributed_order_count as double) / nullif(m.total_site_valid_orders, 0), 4) as search_order_penetration,
    m.total_site_gmv,
    m.search_attributed_gmv,
    round(cast(m.search_attributed_gmv as double) / nullif(cast(m.total_site_gmv as double), 0), 4) as search_gmv_share,

    true as is_synthetic
from monthly_agg as m
left join monthly_users as u
    on m.year_month = u.year_month
order by m.year_month asc
