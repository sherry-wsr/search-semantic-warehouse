-- =============================================================================
-- Model: dws_trade_daily
-- Layer: DWS (dws schema) — 交易域日度轻度汇总表
-- Grain: 1 row per order_purchase_date (日粒度，共 616 个有成交商品项的业务日)
-- Primary Key: order_purchase_date (唯一且与 order_date_key 一一对应)
-- Partition / Incremental Key: order_purchase_date (delete+insert 按日覆盖，支持回溯补数)
-- Metric Definitions (电商通用口径):
--   - gmv: order_status NOT IN ('canceled', 'unavailable') 的 SUM(item_price + freight_value)
--   - merchandise_gmv: 有效订单的纯商品金额 SUM(item_price)
--   - freight_amount: 有效订单的运费总额 SUM(freight_value)
--   - delivered_gmv: 仅 order_status = 'delivered' 的严格履约 GMV
--   - aov (客单价): gmv / valid_order_count
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='order_purchase_date',
        on_schema_change='sync_all_columns'
    )
}}

with items as (
    select *
    from {{ ref('dwd_order_items') }}
    {{ incremental_date_filter('order_purchase_date') }}
),

payments as (
    select *
    from {{ ref('dwd_order_payments') }}
    {{ incremental_date_filter('order_purchase_date') }}
),

-- 1. 按下单日期汇总交易域核心度量（同时保留有效口径、履约口径与取消口径，避免下游口径打架）
item_daily as (
    select
        order_date_key,
        order_purchase_date,

        -- GMV 多口径并行产出
        cast(
            coalesce(sum(case when order_status not in ('canceled', 'unavailable') then gross_item_amount end), 0)
            as decimal(14, 2)
        ) as gmv,
        cast(
            coalesce(sum(case when order_status not in ('canceled', 'unavailable') then item_price end), 0)
            as decimal(14, 2)
        ) as merchandise_gmv,
        cast(
            coalesce(sum(case when order_status not in ('canceled', 'unavailable') then freight_value end), 0)
            as decimal(14, 2)
        ) as freight_amount,
        cast(
            coalesce(sum(case when order_status = 'delivered' then gross_item_amount end), 0)
            as decimal(14, 2)
        ) as delivered_gmv,
        cast(
            coalesce(sum(case when order_status in ('canceled', 'unavailable') then gross_item_amount end), 0)
            as decimal(14, 2)
        ) as canceled_or_unavailable_gmv,

        -- 订单量、商品件数与自然人买家数
        count(distinct case when order_status not in ('canceled', 'unavailable') then order_id end) as valid_order_count,
        count(distinct case when order_status = 'delivered' then order_id end) as delivered_order_count,
        count(distinct order_id) as total_order_count,
        count(case when order_status not in ('canceled', 'unavailable') then 1 end) as valid_item_count,
        count(distinct case when order_status not in ('canceled', 'unavailable') then customer_unique_id end) as unique_buyer_count
    from items
    group by 1, 2
),

-- 2. 按下单日期汇总实付金额（仅统计有效状态订单）
payment_daily as (
    select
        order_purchase_date,
        cast(
            coalesce(sum(case when order_status not in ('canceled', 'unavailable') then payment_value end), 0)
            as decimal(14, 2)
        ) as valid_payment_amount
    from payments
    group by 1
)

-- 3. 拼装交易域日度汇总并派生客单价 (AOV) 与件单比
select
    i.order_date_key,
    i.order_purchase_date,
    i.gmv,
    i.merchandise_gmv,
    i.freight_amount,
    i.delivered_gmv,
    i.canceled_or_unavailable_gmv,
    coalesce(p.valid_payment_amount, cast(0 as decimal(14, 2))) as valid_payment_amount,
    i.valid_order_count,
    i.delivered_order_count,
    i.total_order_count,
    i.valid_item_count,
    i.unique_buyer_count,
    case
        when i.valid_order_count > 0
        then round(i.gmv / i.valid_order_count, 2)
        else null
    end as aov,
    case
        when i.valid_order_count > 0
        then round(cast(i.valid_item_count as double) / i.valid_order_count, 3)
        else null
    end as avg_items_per_order
from item_daily as i
left join payment_daily as p
    on i.order_purchase_date = p.order_purchase_date
