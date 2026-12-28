-- =============================================================================
-- Model: ads_category_topn
-- Layer: ADS (ads schema) — 英文品类 TopN 经营表现宽表
-- Grain: 1 row per category_name_en (全量 74 个英文标准化品类，零葡语残留)
-- Primary Key: category_name_en
-- Partition / Incremental Key: 全量重算（74 行汇总结果表）
-- Metric Definitions:
--   - 仅统计有效订单 (order_status NOT IN ('canceled', 'unavailable'))；
--   - gmv = SUM(item_price + freight_value)，gmv_share_pct = 品类 GMV / 全站总 GMV；
--   - avg_review_score 与 on_time_delivery_rate 先按 (category_name_en, order_id) 去重至订单粒度，
--     避免同品类多件商品订单在评分与履约准时率上被重复加权。
-- =============================================================================

with valid_items as (
    select
        i.order_id,
        i.customer_unique_id,
        i.order_status,
        i.item_price,
        i.freight_value,
        i.gross_item_amount,
        i.delivery_days_actual,
        i.is_delivered_on_time,
        i.is_customer_before_carrier,
        p.category_name_en
    from {{ ref('dwd_order_items') }} as i
    inner join {{ ref('dim_products') }} as p
        on i.product_id = p.product_id
    where i.order_status not in ('canceled', 'unavailable')
),

latest_reviews as (
    select
        order_id,
        review_score
    from {{ ref('dwd_order_reviews') }}
    where is_latest_order_review = true
),

-- 1. 商品项粒度汇总金额、件数、买家数
category_trade as (
    select
        category_name_en,
        cast(sum(gross_item_amount) as decimal(14, 2)) as gmv,
        cast(sum(item_price) as decimal(14, 2)) as merchandise_gmv,
        cast(sum(freight_value) as decimal(14, 2)) as freight_amount,
        cast(
            coalesce(sum(case when order_status = 'delivered' then gross_item_amount end), 0)
            as decimal(14, 2)
        ) as delivered_gmv,
        count(distinct order_id) as valid_order_count,
        count(*) as valid_item_count,
        count(distinct customer_unique_id) as unique_buyer_count,
        round(avg(item_price), 2) as avg_item_price
    from valid_items
    group by 1
),

-- 2. 先去重到 (category_name_en, order_id) 订单粒度，再关联最新评价与履约准时率
category_order_dedup as (
    select
        v.category_name_en,
        v.order_id,
        v.order_status,
        max(v.delivery_days_actual) as delivery_days_actual,
        bool_or(v.is_delivered_on_time) as is_delivered_on_time,
        bool_or(v.is_customer_before_carrier) as is_customer_before_carrier,
        max(r.review_score) as review_score
    from valid_items as v
    left join latest_reviews as r
        on v.order_id = r.order_id
    group by 1, 2, 3
),

category_quality as (
    select
        category_name_en,
        round(avg(review_score), 3) as avg_review_score,
        count(
            case
                when order_status = 'delivered'
                    and delivery_days_actual is not null
                    and not is_customer_before_carrier
                then 1
            end
        ) as valid_sla_order_count,
        count(
            case
                when order_status = 'delivered'
                    and delivery_days_actual is not null
                    and not is_customer_before_carrier
                    and is_delivered_on_time
                then 1
            end
        ) as on_time_order_count
    from category_order_dedup
    group by 1
),

-- 3. 合并全品类排名与占比（含在商品目录存在但无有效成交的品类兜底）
all_categories as (
    select distinct category_name_en
    from {{ ref('dim_products') }}
),

combined as (
    select
        c.category_name_en,
        coalesce(t.gmv, cast(0 as decimal(14, 2))) as gmv,
        coalesce(t.merchandise_gmv, cast(0 as decimal(14, 2))) as merchandise_gmv,
        coalesce(t.freight_amount, cast(0 as decimal(14, 2))) as freight_amount,
        coalesce(t.delivered_gmv, cast(0 as decimal(14, 2))) as delivered_gmv,
        coalesce(t.valid_order_count, 0) as valid_order_count,
        coalesce(t.valid_item_count, 0) as valid_item_count,
        coalesce(t.unique_buyer_count, 0) as unique_buyer_count,
        t.avg_item_price,
        case
            when coalesce(t.valid_order_count, 0) > 0
            then round(t.gmv / t.valid_order_count, 2)
            else null
        end as aov,
        q.avg_review_score,
        case
            when coalesce(q.valid_sla_order_count, 0) > 0
            then round(cast(q.on_time_order_count as double) / q.valid_sla_order_count, 4)
            else null
        end as on_time_delivery_rate
    from all_categories as c
    left join category_trade as t
        on c.category_name_en = t.category_name_en
    left join category_quality as q
        on c.category_name_en = q.category_name_en
),

ranked as (
    select
        row_number() over (order by gmv desc, category_name_en asc) as gmv_rank,
        row_number() over (order by valid_order_count desc, category_name_en asc) as order_count_rank,
        category_name_en,
        gmv,
        merchandise_gmv,
        freight_amount,
        delivered_gmv,
        round(cast(gmv as double) / nullif(sum(gmv) over (), 0), 6) as gmv_share_pct,
        valid_order_count,
        valid_item_count,
        unique_buyer_count,
        avg_item_price,
        aov,
        avg_review_score,
        on_time_delivery_rate
    from combined
)

select
    *,
    (gmv_rank <= 10) as is_top10_gmv,
    (gmv_rank <= 20) as is_top20_gmv
from ranked
order by gmv_rank asc
