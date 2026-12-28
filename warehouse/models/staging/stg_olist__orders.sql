-- =============================================================================
-- Model: stg_olist__orders
-- Layer: Staging (stg)
-- Grain: 1 row per order_id
-- Primary Key: order_id
-- Partition / Incremental Key: order_purchase_ts (订单下单时间)
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_orders') }}
),

standardized as (
    select
        -- 1. 订单与客户标识
        trim(order_id) as order_id,
        trim(customer_id) as customer_id,
        lower(trim(order_status)) as order_status,

        -- 2. 全链路时间戳类型转换：空字符串统一转 NULL，避免强转报错
        cast(nullif(trim(order_purchase_timestamp), '') as timestamp) as order_purchase_ts,
        cast(nullif(trim(order_approved_at), '') as timestamp) as order_approved_ts,
        cast(nullif(trim(order_delivered_carrier_date), '') as timestamp) as order_delivered_carrier_ts,
        cast(nullif(trim(order_delivered_customer_date), '') as timestamp) as order_delivered_customer_ts,
        cast(nullif(trim(order_estimated_delivery_date), '') as timestamp) as order_estimated_delivery_ts,

        -- 3. 派生下单日期（作为下游 DWD/DWS 分区与增量键）
        cast(cast(nullif(trim(order_purchase_timestamp), '') as timestamp) as date) as order_purchase_date,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
