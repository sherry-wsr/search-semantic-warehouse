-- =============================================================================
-- Model: ads_seller_performance
-- Layer: ADS (ads schema) — 卖家综合经营表现与分层评分卡
-- Grain: 1 row per seller_id (覆盖全量 3,095 位卖家)
-- Primary Key: seller_id
-- Partition / Incremental Key: 全量重算（3,095 行卖家宽表）
-- Metric Definitions:
--   - 仅统计有效订单 (order_status NOT IN ('canceled', 'unavailable'))；
--   - 履约准时率、配送时长与评价均分先按 (seller_id, order_id) 去重到订单粒度，避免多件订单重复加权；
--   - seller_tier 基于有效 GMV 百分位划分为 Top 5% / Tier 1 / Tier 2 / Long Tail / No Valid Sales。
-- =============================================================================

with sellers as (
    select
        seller_id,
        seller_city,
        seller_state,
        seller_region
    from {{ ref('dim_sellers') }}
),

valid_items as (
    select
        seller_id,
        order_id,
        order_purchase_date,
        order_status,
        item_price,
        freight_value,
        gross_item_amount,
        delivery_days_actual,
        is_delivered_on_time,
        is_customer_before_carrier
    from {{ ref('dwd_order_items') }}
    where order_status not in ('canceled', 'unavailable')
),

latest_reviews as (
    select
        order_id,
        review_score
    from {{ ref('dwd_order_reviews') }}
    where is_latest_order_review = true
),

-- 1. 卖家商品项级成交汇总
seller_trade as (
    select
        seller_id,
        min(order_purchase_date) as first_sale_date,
        max(order_purchase_date) as last_sale_date,
        count(distinct order_purchase_date) as active_sale_days,
        count(distinct order_id) as valid_order_count,
        count(*) as valid_item_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as gmv,
        cast(sum(item_price) as decimal(14, 2)) as merchandise_gmv
    from valid_items
    group by 1
),

-- 2. 先按 (seller_id, order_id) 去重再汇总履约与评价，保证订单级公平权重
seller_order_dedup as (
    select
        v.seller_id,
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

seller_quality as (
    select
        seller_id,
        count(case when order_status = 'delivered' then 1 end) as delivered_order_count,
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
        ) as on_time_order_count,
        round(
            avg(case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_actual end),
            2
        ) as avg_delivery_days,
        count(review_score) as reviewed_order_count,
        round(avg(review_score), 3) as avg_review_score,
        count(case when review_score <= 2 then 1 end) as negative_review_count
    from seller_order_dedup
    group by 1
),

combined as (
    select
        s.seller_id,
        s.seller_city,
        s.seller_state,
        s.seller_region,
        t.first_sale_date,
        t.last_sale_date,
        coalesce(t.active_sale_days, 0) as active_sale_days,
        coalesce(t.valid_order_count, 0) as valid_order_count,
        coalesce(t.valid_item_count, 0) as valid_item_count,
        coalesce(t.gmv, cast(0 as decimal(14, 2))) as gmv,
        coalesce(t.merchandise_gmv, cast(0 as decimal(14, 2))) as merchandise_gmv,
        case
            when coalesce(t.valid_order_count, 0) > 0
            then round(t.gmv / t.valid_order_count, 2)
            else null
        end as aov,
        coalesce(q.delivered_order_count, 0) as delivered_order_count,
        coalesce(q.valid_sla_order_count, 0) as valid_sla_order_count,
        case
            when coalesce(q.valid_sla_order_count, 0) > 0
            then round(cast(q.on_time_order_count as double) / q.valid_sla_order_count, 4)
            else null
        end as on_time_delivery_rate,
        q.avg_delivery_days,
        coalesce(q.reviewed_order_count, 0) as reviewed_order_count,
        q.avg_review_score,
        case
            when coalesce(q.reviewed_order_count, 0) > 0
            then round(cast(q.negative_review_count as double) / q.reviewed_order_count, 4)
            else null
        end as negative_review_rate
    from sellers as s
    left join seller_trade as t
        on s.seller_id = t.seller_id
    left join seller_quality as q
        on s.seller_id = q.seller_id
),

ranked as (
    select
        *,
        row_number() over (order by gmv desc, valid_order_count desc, seller_id asc) as seller_gmv_rank,
        percent_rank() over (order by gmv desc) as gmv_top_pct_rank
    from combined
)

select
    seller_id,
    seller_city,
    seller_state,
    seller_region,
    first_sale_date,
    last_sale_date,
    active_sale_days,
    valid_order_count,
    valid_item_count,
    gmv,
    merchandise_gmv,
    aov,
    delivered_order_count,
    valid_sla_order_count,
    on_time_delivery_rate,
    avg_delivery_days,
    reviewed_order_count,
    avg_review_score,
    negative_review_rate,
    seller_gmv_rank,
    case
        when gmv <= 0 then 'No Valid Sales'
        when gmv_top_pct_rank <= 0.05 then 'Top 5%'
        when gmv_top_pct_rank <= 0.20 then 'Tier 1 (Top 20%)'
        when gmv_top_pct_rank <= 0.50 then 'Tier 2 (Mid)'
        else 'Long Tail'
    end as seller_tier
from ranked
order by seller_gmv_rank asc
