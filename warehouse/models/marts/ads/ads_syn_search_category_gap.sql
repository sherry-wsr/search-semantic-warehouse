-- =============================================================================
-- Model: ads_syn_search_category_gap
-- Layer: ADS (ads schema) — [SYNTHETIC SEARCH x REAL OLIST] 品类搜索需求 vs 实际销售差距分析宽表
-- Grain: 1 row per category_name_en (全量 74 个标准英文品类)
-- Primary Key: category_name_en
-- Partition / Incremental Key: 全量重算（74 行品类供需分析宽表）
-- Business Value (跨域核心差异化指标):
--   通过共享一致的英文品类维度 category_name_en，打通“搜索需求侧（搜索量占比、零结果率、无点击率）”
--   与“交易供给侧（在售 SKU 数、实际 GMV 占比、搜索贡献 GMV）”，识别高需求但供给不足的品类招商机会：
--   - demand_sales_share_gap = search_share_pct - gmv_share_pct（正值越大，说明搜索需求越远超实际成交占比）
--   - demand_to_supply_ratio = search_request_count / catalog_sku_count（单 SKU 承载搜索请求数，反映供给紧缺度）
-- =============================================================================

with sku_supply as (
    select
        category_name_en,
        count(*) as catalog_sku_count
    from {{ ref('dim_products') }}
    group by 1
),

sales_cat as (
    select
        category_name_en,
        gmv,
        gmv_share_pct,
        valid_order_count,
        avg_review_score,
        on_time_delivery_rate
    from {{ ref('ads_category_topn') }}
),

-- 1. 按搜索意图品类汇总搜索需求侧漏斗指标
search_cat as (
    select
        query_category_en as category_name_en,
        count(*) as search_request_count,
        count(distinct customer_unique_id) as searching_customer_count,
        sum(case when is_zero_result then 1 else 0 end) as zero_result_request_count,
        sum(case when not is_zero_result then 1 else 0 end) as has_result_request_count,
        sum(case when has_click then 1 else 0 end) as clicked_request_count,
        sum(case when is_no_click_with_results then 1 else 0 end) as no_click_with_results_count,
        sum(case when has_attributed_order then 1 else 0 end) as converting_search_count
    from {{ ref('dwd_syn_search_requests') }}
    group by 1
),

-- 2. 按成交商品实际所属品类汇总 24h Last-Click 搜索贡献订单与 GMV（确保与全局归因 GMV 严格守恒）
attr_cat as (
    select
        category_name_en,
        count(distinct order_id) as search_attributed_order_count,
        count(*) as search_attributed_item_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as search_attributed_gmv
    from {{ ref('dwd_syn_search_order_attribution') }}
    group by 1
),

combined as (
    select
        sup.category_name_en,
        sup.catalog_sku_count,

        -- 搜索需求侧
        coalesce(sr.search_request_count, 0) as search_request_count,
        coalesce(sr.searching_customer_count, 0) as searching_customer_count,
        round(
            cast(coalesce(sr.search_request_count, 0) as double)
            / nullif(sum(coalesce(sr.search_request_count, 0)) over (), 0),
            6
        ) as search_share_pct,
        round(
            cast(coalesce(sr.zero_result_request_count, 0) as double) / nullif(sr.search_request_count, 0),
            4
        ) as zero_result_rate,
        round(
            cast(coalesce(sr.clicked_request_count, 0) as double) / nullif(sr.search_request_count, 0),
            4
        ) as search_ctr,
        round(
            cast(coalesce(sr.no_click_with_results_count, 0) as double) / nullif(sr.has_result_request_count, 0),
            4
        ) as no_click_rate_with_results,
        round(
            cast(coalesce(sr.converting_search_count, 0) as double) / nullif(sr.search_request_count, 0),
            4
        ) as search_cvr,

        -- 实际销售与搜索归因侧
        coalesce(sa.valid_order_count, 0) as valid_order_count,
        coalesce(sa.gmv, cast(0 as decimal(14, 2))) as gmv,
        coalesce(sa.gmv_share_pct, 0.0) as gmv_share_pct,
        coalesce(att.search_attributed_order_count, 0) as search_attributed_order_count,
        coalesce(att.search_attributed_gmv, cast(0 as decimal(14, 2))) as search_attributed_gmv,
        round(
            cast(coalesce(att.search_attributed_gmv, 0) as double) / nullif(cast(sa.gmv as double), 0),
            4
        ) as search_gmv_share,

        -- 供需差距核心诊断指标
        round(
            (
                cast(coalesce(sr.search_request_count, 0) as double)
                / nullif(sum(coalesce(sr.search_request_count, 0)) over (), 0)
            ) - coalesce(sa.gmv_share_pct, 0.0),
            6
        ) as demand_sales_share_gap,
        round(
            cast(coalesce(sr.search_request_count, 0) as double) / nullif(sup.catalog_sku_count, 0),
            2
        ) as searches_per_sku,

        sa.avg_review_score,
        sa.on_time_delivery_rate,
        true as is_synthetic
    from sku_supply as sup
    left join sales_cat as sa
        on sup.category_name_en = sa.category_name_en
    left join search_cat as sr
        on sup.category_name_en = sr.category_name_en
    left join attr_cat as att
        on sup.category_name_en = att.category_name_en
)

select
    row_number() over (order by demand_sales_share_gap desc, search_request_count desc) as opportunity_rank,
    *,
    case
        when demand_sales_share_gap >= 0.005
            and (coalesce(zero_result_rate, 0) >= 0.08 or coalesce(search_cvr, 1) < 0.12)
        then 'Supply-Constrained Opportunity'
        when demand_sales_share_gap >= 0.005
        then 'High-Demand Low-Conversion'
        when demand_sales_share_gap <= -0.005
        then 'Core Over-Performing'
        else 'Balanced'
    end as gap_segment
from combined
order by opportunity_rank asc
