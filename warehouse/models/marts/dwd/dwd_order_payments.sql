-- =============================================================================
-- Model: dwd_order_payments
-- Layer: DWD (dwd schema) — 订单支付流水事实表
-- Grain: 1 row per (order_id, payment_sequential) — 一行一笔支付拆分记录 (103,886 rows)
-- Primary Key: order_payment_sk = md5(order_id || '|' || payment_sequential)
-- Partition / Incremental Key: order_purchase_date (按日 delete+insert 分区覆盖，与交易域同分区对齐)
-- Cleaning & Anomaly Strategy:
--   1. 9 笔 payment_value <= 0（均为 0.00，多为未生效券或 not_defined）-> is_zero_or_negative_payment；
--   2. 2 笔信用卡支付 payment_installments = 0（业务上分期数至少为 1）-> is_invalid_installments；
--   3. 3 笔 payment_type = 'not_defined' -> is_undefined_payment_type；
--   保留全部原始流水并显式打标，确保阶段 2 订单金额 vs 支付金额财务对账不丢数。
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='order_purchase_date',
        on_schema_change='sync_all_columns'
    )
}}

with payments as (
    select * from {{ ref('stg_olist__order_payments') }}
),

orders as (
    select
        order_id,
        customer_id,
        order_status,
        order_purchase_date,
        order_purchase_ts
    from {{ ref('stg_olist__orders') }}
    -- 将增量/补数日期条件提前下推至订单头表
    {{ incremental_date_filter('order_purchase_date') }}
),

customers_map as (
    select
        customer_id,
        customer_unique_id
    from {{ ref('stg_olist__customers') }}
),

joined as (
    select
        -- 1. 代理主键与复合业务键
        md5(p.order_id || '|' || cast(p.payment_sequential as varchar)) as order_payment_sk,
        p.order_id,
        p.payment_sequential,

        -- 2. 订单与客户上下文（含 dim_date.date_key 补全星型模型）
        cast(strftime(o.order_purchase_date, '%Y%m%d') as integer) as order_date_key,
        o.customer_id,
        cm.customer_unique_id,
        o.order_status,
        o.order_purchase_date,
        o.order_purchase_ts,

        -- 3. 支付属性与金额
        p.payment_type,
        p.payment_installments,
        p.payment_value,

        -- 4. 异常标记（只标记不删除）
        (p.payment_value <= 0) as is_zero_or_negative_payment,
        (p.payment_installments is null or p.payment_installments <= 0) as is_invalid_installments,
        (p.payment_type = 'not_defined') as is_undefined_payment_type,
        (
            p.payment_value <= 0
            or p.payment_installments is null
            or p.payment_installments <= 0
            or p.payment_type = 'not_defined'
        ) as has_any_anomaly,

        p._batch_id,
        p._loaded_at
    from payments as p
    inner join orders as o
        on p.order_id = o.order_id
    inner join customers_map as cm
        on o.customer_id = cm.customer_id
)

select * from joined
