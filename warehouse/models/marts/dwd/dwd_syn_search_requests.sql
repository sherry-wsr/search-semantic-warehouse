-- =============================================================================
-- Model: dwd_syn_search_requests
-- Layer: DWD (dwd schema) — [SYNTHETIC DATA] 搜索行为主事实表
-- Grain: 1 row per search_id (一次搜索请求, 347,321 rows)
-- Primary Key: search_id
-- Partition / Incremental Key: search_date (按日 delete+insert 分区覆盖，支持回溯补数)
-- Shared Conformed Dimensions:
--   - search_date_key -> dim_date.date_key
--   - customer_sk     -> dim_customers.customer_sk (SCD2 历史时点关联)
--   - query_category_en -> 与 dim_products.category_name_en 完全一致
-- Funnel Flags:
--   - is_zero_result: result_count = 0（无召回结果）
--   - has_click: click_count > 0（至少发生 1 次点击）
--   - is_no_click_with_results: result_count > 0 AND click_count = 0（有结果但无点击）
--   - is_unclicked: click_count = 0（全部未点击请求，含零结果与有结果未点击）
--   - has_attributed_order: 该次搜索在 24h Last-Click 窗口内促成真实 Olist 订单
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='search_date',
        on_schema_change='sync_all_columns'
    )
}}

with requests as (
    select *
    from {{ ref('stg_syn_search__requests') }}
    -- 24h 归因窗口要求显式增补/追平时额外回看 1 天，确保前夜搜索在次日成单后回填归因 GMV
    {{ incremental_date_filter('search_date', extra_start_lookback_days=1) }}
),

customers_map as (
    select
        customer_id,
        customer_unique_id
    from {{ ref('stg_olist__customers') }}
),

dim_cust as (
    select
        customer_sk,
        customer_unique_id,
        valid_from,
        valid_to,
        version_number
    from {{ ref('dim_customers') }}
),

-- 1. 按 search_id 聚合曝光坑位数
impressions_agg as (
    select
        search_id,
        count(*) as impression_count,
        max(rank_position) as max_impression_rank
    from {{ ref('stg_syn_search__impressions') }}
    group by 1
),

-- 2. 按 search_id 聚合点击次数、最高点击坑位与首击时延
clicks_agg as (
    select
        c.search_id,
        count(*) as click_count,
        min(c.rank_position) as best_clicked_rank,
        bool_or(c.rank_position <= 3) as has_top3_click,
        min(c.click_ts) as first_click_ts
    from {{ ref('stg_syn_search__clicks') }} as c
    group by 1
),

-- 3. 按 search_id 聚合 24h Last-Click 归因到的真实 Olist 订单量与 GMV
attribution_agg as (
    select
        search_id,
        count(distinct order_id) as attributed_order_count,
        count(*) as attributed_item_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as attributed_gmv
    from {{ ref('dwd_syn_search_order_attribution') }}
    group by 1
),

base_joined as (
    select
        r.search_id,
        r.session_id,
        cast(strftime(r.search_date, '%Y%m%d') as integer) as search_date_key,
        r.search_date,
        r.search_ts,

        r.customer_id,
        cm.customer_unique_id,
        r.query_text,
        r.query_category_en,
        r.device_type,
        r.result_count,

        coalesce(imp.impression_count, 0) as impression_count,
        coalesce(clk.click_count, 0) as click_count,
        clk.best_clicked_rank,
        coalesce(clk.has_top3_click, false) as has_top3_click,
        case
            when clk.first_click_ts is not null and clk.first_click_ts >= r.search_ts
            then datediff('second', r.search_ts, clk.first_click_ts)
            else null
        end as first_click_delay_seconds,

        coalesce(att.attributed_order_count, 0) as attributed_order_count,
        coalesce(att.attributed_item_count, 0) as attributed_item_count,
        coalesce(att.attributed_gmv, cast(0 as decimal(14, 2))) as attributed_gmv,

        -- 漏斗状态布尔标记
        (r.result_count = 0) as is_zero_result,
        (coalesce(imp.impression_count, 0) > 0) as has_impression,
        (coalesce(clk.click_count, 0) > 0) as has_click,
        (r.result_count > 0 and coalesce(clk.click_count, 0) = 0) as is_no_click_with_results,
        (coalesce(clk.click_count, 0) = 0) as is_unclicked,
        (coalesce(att.attributed_order_count, 0) > 0) as has_attributed_order,

        -- 显式数据质量与合成标记
        (
            r.result_count < 0
            or (r.result_count = 0 and coalesce(clk.click_count, 0) > 0)
            or (clk.first_click_ts is not null and clk.first_click_ts < r.search_ts)
        ) as has_any_anomaly,
        r.is_synthetic,
        r._batch_id,
        r._loaded_at
    from requests as r
    inner join customers_map as cm
        on r.customer_id = cm.customer_id
    left join impressions_agg as imp
        on r.search_id = imp.search_id
    left join clicks_agg as clk
        on r.search_id = clk.search_id
    left join attribution_agg as att
        on r.search_id = att.search_id
)

-- 4. Point-in-Time 关联 SCD2 dim_customers 获取搜索当刻的 customer_sk（首单前浏览搜索回退 v1）
select
    b.*,
    coalesce(pit.customer_sk, v1.customer_sk) as customer_sk
from base_joined as b
left join dim_cust as pit
    on b.customer_unique_id = pit.customer_unique_id
    and b.search_ts >= pit.valid_from
    and b.search_ts < pit.valid_to
left join dim_cust as v1
    on b.customer_unique_id = v1.customer_unique_id
    and v1.version_number = 1
