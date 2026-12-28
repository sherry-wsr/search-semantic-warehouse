-- =============================================================================
-- Model: dws_syn_search_rank_ctr
-- Layer: DWS (dws schema) — [SYNTHETIC DATA] 搜索结果坑位排名位置衰减（Position Bias）汇总表
-- Grain: 1 row per rank_position (1..8)
-- Primary Key: rank_position
-- Purpose:
--   验证搜索结果排序坑位对点击率与转化的边际影响（Rank 1 vs Rank 2..8），
--   体现三表埋点（requests / impressions / clicks）相较单宽表的分析深度。
-- =============================================================================

with imp_by_rank as (
    select
        rank_position,
        count(*) as impression_count
    from {{ ref('stg_syn_search__impressions') }}
    group by 1
),

clk_by_rank as (
    select
        rank_position,
        count(*) as click_count
    from {{ ref('stg_syn_search__clicks') }}
    group by 1
),

attr_by_rank as (
    select
        clicked_rank_position as rank_position,
        count(*) as attributed_item_count,
        count(distinct order_id) as attributed_order_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as attributed_gmv
    from {{ ref('dwd_syn_search_order_attribution') }}
    group by 1
)

select
    i.rank_position,
    i.impression_count,
    coalesce(c.click_count, 0) as click_count,
    round(cast(coalesce(c.click_count, 0) as double) / nullif(i.impression_count, 0), 4) as position_ctr,
    round(
        cast(coalesce(c.click_count, 0) as double) / nullif(sum(coalesce(c.click_count, 0)) over (), 0),
        4
    ) as click_share_pct,
    coalesce(a.attributed_order_count, 0) as attributed_order_count,
    coalesce(a.attributed_item_count, 0) as attributed_item_count,
    coalesce(a.attributed_gmv, cast(0 as decimal(14, 2))) as attributed_gmv,
    round(
        cast(coalesce(a.attributed_order_count, 0) as double) / nullif(coalesce(c.click_count, 0), 0),
        4
    ) as click_to_order_rate,
    true as is_synthetic
from imp_by_rank as i
left join clk_by_rank as c
    on i.rank_position = c.rank_position
left join attr_by_rank as a
    on i.rank_position = a.rank_position
order by i.rank_position asc
