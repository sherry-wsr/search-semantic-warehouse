-- =============================================================================
-- Model: stg_olist__order_items
-- Layer: Staging (stg)
-- Grain: 1 row per (order_id, order_item_id)
-- Primary Key: (order_id, order_item_id)
-- Partition / Incremental Key: shipping_limit_ts（下游关联订单后使用 order_purchase_date）
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_order_items') }}
),

standardized as (
    select
        -- 1. 复合主键与外键
        trim(order_id) as order_id,
        cast(trim(order_item_id) as integer) as order_item_id,
        trim(product_id) as product_id,
        trim(seller_id) as seller_id,

        -- 2. 物流发货截止时间
        cast(nullif(trim(shipping_limit_date), '') as timestamp) as shipping_limit_ts,

        -- 3. 金额字段统一转为 DECIMAL(12, 2)，避免 DOUBLE 浮点精度漂移影响财务对账
        cast(nullif(trim(price), '') as decimal(12, 2)) as item_price,
        cast(nullif(trim(freight_value), '') as decimal(12, 2)) as freight_value,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
