-- =============================================================================
-- Model: ads_regional_sales
-- Layer: ADS (ads schema) — 巴西五大区与 27 州销售、物流及体验宽表
-- Grain: 1 row per customer_state (全量 27 个巴西联邦州，归属 5 大地理区)
-- Primary Key: customer_state
-- Partition / Incremental Key: 全量重算（27 行地区宽表）
-- Design Highlight (SCD2 历史时点归属):
--   通过 dwd_order_items.customer_sk 关联 dim_customers（而非仅关联当前态），
--   确保 2017 年订单精确归属至客户在 2017 年下单当刻居住的州/大区，体现 SCD2 真实业务价值。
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
        -- 使用下单当刻的 SCD2 历史客户州与大区
        c.customer_region,
        c.customer_state
    from {{ ref('dwd_order_items') }} as i
    inner join {{ ref('dim_customers') }} as c
        on i.customer_sk = c.customer_sk
    where i.order_status not in ('canceled', 'unavailable')
),

latest_reviews as (
    select
        order_id,
        review_score
    from {{ ref('dwd_order_reviews') }}
    where is_latest_order_review = true
),

-- 1. 州级交易汇总
state_trade as (
    select
        customer_region,
        customer_state,
        count(distinct order_id) as valid_order_count,
        count(distinct customer_unique_id) as unique_buyer_count,
        count(*) as valid_item_count,
        cast(sum(gross_item_amount) as decimal(14, 2)) as gmv,
        cast(sum(item_price) as decimal(14, 2)) as merchandise_gmv,
        cast(sum(freight_value) as decimal(14, 2)) as freight_amount
    from valid_items
    group by 1, 2
),

-- 2. 先去重到 (customer_state, order_id) 再计算州级配送时效、准时率与评分
state_order_dedup as (
    select
        v.customer_state,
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

state_quality as (
    select
        customer_state,
        round(
            avg(case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_actual end),
            2
        ) as avg_delivery_days,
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
        round(avg(review_score), 3) as avg_review_score
    from state_order_dedup
    group by 1
)

select
    row_number() over (order by t.gmv desc, t.customer_state asc) as state_gmv_rank,
    t.customer_region,
    t.customer_state,
    t.valid_order_count,
    t.unique_buyer_count,
    t.valid_item_count,
    t.gmv,
    t.merchandise_gmv,
    t.freight_amount,
    round(cast(t.freight_amount as double) / nullif(t.gmv, 0), 4) as freight_to_gmv_ratio,
    round(cast(t.gmv as double) / nullif(sum(t.gmv) over (), 0), 6) as gmv_share_pct,
    round(t.gmv / nullif(t.valid_order_count, 0), 2) as aov,
    q.avg_delivery_days,
    case
        when q.valid_sla_order_count > 0
        then round(cast(q.on_time_order_count as double) / q.valid_sla_order_count, 4)
        else null
    end as on_time_delivery_rate,
    q.avg_review_score
from state_trade as t
left join state_quality as q
    on t.customer_state = q.customer_state
order by state_gmv_rank asc
