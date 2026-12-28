-- =============================================================================
-- Model: ads_customer_cohort_retention
-- Layer: ADS (ads schema) — 客户月度同期群留存与累计 LTV 宽表
-- Grain: 1 row per (cohort_month, months_since_first_order)
-- Primary Key: cohort_period_sk = cohort_month || '|M' || months_since_first_order
-- Partition / Incremental Key: cohort_month (全量重算同期群矩阵)
-- Metric Definitions:
--   - 按自然人 customer_unique_id（非单笔订单 customer_id）识别首次有效下单月份作为 cohort_month；
--   - 仅统计有效订单 (order_status NOT IN ('canceled', 'unavailable'))；
--   - retention_rate = retained_customers / cohort_size（M0 恒为 1.0000，M1+ 为复购留存率）；
--   - ltv_to_date = cumulative_cohort_gmv / cohort_size（截至该账龄月的人均累计 GMV）。
-- =============================================================================

with valid_orders as (
    -- 1. 按订单汇总每位自然人的有效交易与下单月份（关联 dim_date 获取统一 year_month）
    select
        i.customer_unique_id,
        i.order_id,
        date_trunc('month', d.full_date)::date as order_month_date,
        d.year_month as order_month,
        cast(sum(i.gross_item_amount) as decimal(14, 2)) as order_gmv
    from {{ ref('dwd_order_items') }} as i
    inner join {{ ref('dim_date') }} as d
        on i.order_date_key = d.date_key
    where i.order_status not in ('canceled', 'unavailable')
    group by 1, 2, 3, 4
),

-- 2. 计算每位自然人的首单月份（Cohort 归属）
customer_first_order as (
    select
        customer_unique_id,
        min(order_month_date) as cohort_month_date,
        strftime(min(order_month_date), '%Y-%m') as cohort_month
    from valid_orders
    group by 1
),

cohort_sizes as (
    select
        cohort_month,
        cohort_month_date,
        count(*) as cohort_size
    from customer_first_order
    group by 1, 2
),

-- 3. 计算每笔订单相对首单月份的账龄月数 (months_since_first_order = 0, 1, 2, ...)
cohort_activity as (
    select
        c.cohort_month,
        v.order_month,
        cast(datediff('month', c.cohort_month_date, v.order_month_date) as integer) as months_since_first_order,
        count(distinct v.customer_unique_id) as retained_customers,
        count(distinct v.order_id) as cohort_period_orders,
        cast(sum(v.order_gmv) as decimal(14, 2)) as cohort_period_gmv
    from valid_orders as v
    inner join customer_first_order as c
        on v.customer_unique_id = c.customer_unique_id
    group by 1, 2, 3
),

-- 4. 关联 Cohort 初始人数并计算留存率与截至当期账龄的累计人均 LTV
final as (
    select
        a.cohort_month || '|M' || cast(a.months_since_first_order as varchar) as cohort_period_sk,
        a.cohort_month,
        a.order_month,
        a.months_since_first_order,
        s.cohort_size,
        a.retained_customers,
        round(cast(a.retained_customers as double) / s.cohort_size, 6) as retention_rate,
        a.cohort_period_orders,
        a.cohort_period_gmv,
        cast(
            sum(a.cohort_period_gmv) over (
                partition by a.cohort_month
                order by a.months_since_first_order asc
                rows between unbounded preceding and current row
            ) as decimal(14, 2)
        ) as cumulative_cohort_gmv
    from cohort_activity as a
    inner join cohort_sizes as s
        on a.cohort_month = s.cohort_month
)

select
    *,
    round(cast(cumulative_cohort_gmv as double) / cohort_size, 2) as ltv_to_date
from final
order by cohort_month asc, months_since_first_order asc
