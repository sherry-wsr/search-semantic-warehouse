-- =============================================================================
-- Model: dws_fulfillment_daily
-- Layer: DWS (dws schema) — 履约域日度轻度汇总表
-- Grain: 1 row per order_purchase_date
-- Primary Key: order_purchase_date (与 order_date_key 一一对应)
-- Partition / Incremental Key: order_purchase_date (delete+insert 按日覆盖)
-- Design Note:
--   履约时效是“订单级”属性，不能直接按商品项行数求均值（否则多件订单会被重复加权）。
--   因此先在 CTE 中按 order_id 去重到订单粒度，再排除缺签收时间或时间倒挂的异常订单计算 SLA。
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='order_purchase_date',
        on_schema_change='sync_all_columns'
    )
}}

with order_level as (
    -- 1. 从商品项明细去重到订单粒度（同一订单下各商品项共享相同的订单履约时间戳）
    select
        order_id,
        order_date_key,
        order_purchase_date,
        order_status,
        max(delivery_days_actual) as delivery_days_actual,
        max(delivery_days_estimated) as delivery_days_estimated,
        bool_or(is_delivered_on_time) as is_delivered_on_time,
        bool_or(is_missing_delivery_ts) as is_missing_delivery_ts,
        bool_or(is_carrier_before_approved) as is_carrier_before_approved,
        bool_or(is_customer_before_carrier) as is_customer_before_carrier
    from {{ ref('dwd_order_items') }}
    {{ incremental_date_filter('order_purchase_date') }}
    group by 1, 2, 3, 4
),

-- 2. 按下单日期聚合履约时长与准时率指标
daily_agg as (
    select
        order_date_key,
        order_purchase_date,
        count(*) as total_order_count,
        count(case when order_status = 'delivered' then 1 end) as delivered_order_count,

        -- 有效 SLA 分母：已签收、有合法配送时长、且不存在“客户签收早于承运商揽收”时间倒挂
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

        count(
            case
                when order_status = 'delivered'
                    and delivery_days_actual is not null
                    and not is_customer_before_carrier
                    and not is_delivered_on_time
                then 1
            end
        ) as late_order_count,

        -- 配送时效分布（均值 / 中位数 / P90）与预计时长对比
        round(
            avg(case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_actual end),
            2
        ) as avg_delivery_days,
        round(
            median(case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_actual end),
            2
        ) as median_delivery_days,
        round(
            quantile_cont(
                case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_actual end,
                0.90
            ),
            2
        ) as p90_delivery_days,
        round(
            avg(case when order_status = 'delivered' and not is_customer_before_carrier then delivery_days_estimated end),
            2
        ) as avg_estimated_days,
        round(
            avg(
                case
                    when order_status = 'delivered'
                        and delivery_days_actual is not null
                        and delivery_days_estimated is not null
                        and not is_customer_before_carrier
                    then delivery_days_actual - delivery_days_estimated
                end
            ),
            2
        ) as avg_delay_days,

        -- 物流时间戳异常订单数（便于质量大盘监控）
        count(
            case
                when is_missing_delivery_ts or is_carrier_before_approved or is_customer_before_carrier
                then 1
            end
        ) as logistics_anomaly_order_count
    from order_level
    group by 1, 2
)

select
    order_date_key,
    order_purchase_date,
    total_order_count,
    delivered_order_count,
    valid_sla_order_count,
    on_time_order_count,
    late_order_count,
    case
        when valid_sla_order_count > 0
        then round(cast(on_time_order_count as double) / valid_sla_order_count, 4)
        else null
    end as on_time_delivery_rate,
    avg_delivery_days,
    median_delivery_days,
    p90_delivery_days,
    avg_estimated_days,
    avg_delay_days,
    logistics_anomaly_order_count
from daily_agg
