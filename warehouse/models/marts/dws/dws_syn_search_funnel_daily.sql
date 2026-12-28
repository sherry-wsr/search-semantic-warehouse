-- =============================================================================
-- Model: dws_syn_search_funnel_daily
-- Layer: DWS (dws schema) — [SYNTHETIC SEARCH x REAL OLIST] 搜索漏斗与跨域归因日汇总表
-- Grain: 1 row per calendar business day (date_key / biz_date)
-- Primary Key: biz_date (与 date_key 一一对应)
-- Partition / Incremental Key: biz_date (按日 delete+insert 覆盖)
-- Design Highlight (跨午夜时间基准对齐 — 避免穿透率 > 100%):
--   1. 搜索漏斗与转化率 (CTR / 零结果率 / 无点击率 / Search CVR) 按 search_date 归集：
--      分子与分母同属“当日发起的搜索请求”；
--   2. 搜索渗透率与搜索贡献 GMV 占比 (Search Penetration / Search GMV Share) 按 order_purchase_date 归集：
--      分子取当日下单且被 24h 内搜索点击归因的订单/GMV，分母取当日全站有效订单/GMV，
--      严格消除“前夜 23:30 搜索、次日 00:15 下单”跨日窗口导致的比例失真。
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='biz_date',
        on_schema_change='sync_all_columns'
    )
}}

with search_daily as (
    -- 1. 搜索侧日汇总（按 search_date 统计搜索行为与 24h 归因转化）
    select
        search_date_key as date_key,
        search_date as biz_date,
        count(*) as search_request_count,
        count(distinct session_id) as search_session_count,
        count(distinct customer_unique_id) as searching_customer_count,

        sum(case when is_zero_result then 1 else 0 end) as zero_result_request_count,
        sum(case when not is_zero_result then 1 else 0 end) as has_result_request_count,
        sum(case when has_click then 1 else 0 end) as clicked_request_count,
        sum(case when is_no_click_with_results then 1 else 0 end) as no_click_with_results_count,
        sum(case when is_unclicked then 1 else 0 end) as unclicked_request_count,
        sum(case when has_top3_click then 1 else 0 end) as top3_clicked_request_count,

        sum(impression_count) as total_impressions,
        sum(click_count) as total_clicks,

        -- 按搜索日归集的转化请求数与归因 GMV（用于计算搜索 CVR）
        sum(case when has_attributed_order then 1 else 0 end) as converting_search_count,
        cast(sum(attributed_gmv) as decimal(14, 2)) as search_cohort_attributed_gmv
    from {{ ref('dwd_syn_search_requests') }}
    -- 与 24h 归因窗口对齐，追平 start_date 时额外回刷前 1 天以更新前夜搜索的转化数
    {{ incremental_date_filter('search_date', 'biz_date', extra_start_lookback_days=1) }}
    group by 1, 2
),

-- 2. 订单侧日汇总（按 order_purchase_date 统计全站有效订单与 GMV）
trade_daily as (
    select
        order_date_key as date_key,
        order_purchase_date as biz_date,
        gmv as total_site_gmv,
        valid_order_count as total_site_valid_orders,
        unique_buyer_count as total_site_buyers
    from {{ ref('dws_trade_daily') }}
    {{ incremental_date_filter('order_purchase_date', 'biz_date', extra_start_lookback_days=1) }}
),

-- 3. 按下单日归集的搜索贡献订单、买家与 GMV（与 trade_daily 同时间基准对齐）
order_date_attr as (
    select
        order_date_key as date_key,
        order_purchase_date as biz_date,
        count(distinct order_id) as search_attributed_order_count,
        count(distinct customer_unique_id) as search_attributed_buyer_count,
        count(*) as search_attributed_item_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as search_attributed_gmv
    from {{ ref('dwd_syn_search_order_attribution') }}
    {{ incremental_date_filter('order_purchase_date', 'biz_date', extra_start_lookback_days=1) }}
    group by 1, 2
),

all_dates as (
    select date_key, biz_date from search_daily
    union
    select date_key, biz_date from trade_daily
)

select
    d.date_key,
    d.biz_date,

    -- 搜索漏斗绝对量
    coalesce(s.search_request_count, 0) as search_request_count,
    coalesce(s.search_session_count, 0) as search_session_count,
    coalesce(s.searching_customer_count, 0) as searching_customer_count,
    coalesce(s.zero_result_request_count, 0) as zero_result_request_count,
    coalesce(s.has_result_request_count, 0) as has_result_request_count,
    coalesce(s.clicked_request_count, 0) as clicked_request_count,
    coalesce(s.no_click_with_results_count, 0) as no_click_with_results_count,
    coalesce(s.unclicked_request_count, 0) as unclicked_request_count,
    coalesce(s.total_impressions, 0) as total_impressions,
    coalesce(s.total_clicks, 0) as total_clicks,
    coalesce(s.converting_search_count, 0) as converting_search_count,

    -- 搜索核心比率（严格按搜索日口径）
    case
        when coalesce(s.search_request_count, 0) > 0
        then round(cast(s.zero_result_request_count as double) / s.search_request_count, 4)
        else null
    end as zero_result_rate,
    case
        when coalesce(s.search_request_count, 0) > 0
        then round(cast(s.clicked_request_count as double) / s.search_request_count, 4)
        else null
    end as search_ctr,
    case
        when coalesce(s.has_result_request_count, 0) > 0
        then round(cast(s.no_click_with_results_count as double) / s.has_result_request_count, 4)
        else null
    end as no_click_rate_with_results,
    case
        when coalesce(s.search_request_count, 0) > 0
        then round(cast(s.unclicked_request_count as double) / s.search_request_count, 4)
        else null
    end as overall_unclicked_rate,
    case
        when coalesce(s.total_impressions, 0) > 0
        then round(cast(s.total_clicks as double) / s.total_impressions, 4)
        else null
    end as impression_ctr,
    case
        when coalesce(s.search_request_count, 0) > 0
        then round(cast(s.converting_search_count as double) / s.search_request_count, 4)
        else null
    end as search_cvr,
    case
        when coalesce(s.clicked_request_count, 0) > 0
        then round(cast(s.converting_search_count as double) / s.clicked_request_count, 4)
        else null
    end as click_to_order_cvr,

    -- 跨域归因指标（严格按下单日基准对齐全站交易大盘）
    coalesce(t.total_site_valid_orders, 0) as total_site_valid_orders,
    coalesce(t.total_site_gmv, cast(0 as decimal(14, 2))) as total_site_gmv,
    coalesce(a.search_attributed_order_count, 0) as search_attributed_order_count,
    coalesce(a.search_attributed_buyer_count, 0) as search_attributed_buyer_count,
    coalesce(a.search_attributed_gmv, cast(0 as decimal(14, 2))) as search_attributed_gmv,
    case
        when coalesce(t.total_site_valid_orders, 0) > 0
        then round(cast(coalesce(a.search_attributed_order_count, 0) as double) / t.total_site_valid_orders, 4)
        else null
    end as search_order_penetration,
    case
        when coalesce(t.total_site_gmv, 0) > 0
        then round(cast(coalesce(a.search_attributed_gmv, 0) as double) / cast(t.total_site_gmv as double), 4)
        else null
    end as search_gmv_share,

    true as is_synthetic
from all_dates as d
left join search_daily as s
    on d.biz_date = s.biz_date
left join trade_daily as t
    on d.biz_date = t.biz_date
left join order_date_attr as a
    on d.biz_date = a.biz_date
order by d.biz_date asc
