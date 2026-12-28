-- =============================================================================
-- Model: stg_olist__order_payments
-- Layer: Staging (stg)
-- Grain: 1 row per (order_id, payment_sequential)
-- Primary Key: (order_id, payment_sequential)
-- Partition / Incremental Key: _loaded_at（下游关联订单后按 order_purchase_date 分区）
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_order_payments') }}
),

standardized as (
    select
        -- 1. 复合主键：同一订单可拆分多笔支付（如代金券 + 信用卡）
        trim(order_id) as order_id,
        cast(trim(payment_sequential) as integer) as payment_sequential,

        -- 2. 支付方式、分期数与金额（DECIMAL(12, 2) 保障对账精度）
        lower(trim(payment_type)) as payment_type,
        cast(nullif(trim(payment_installments), '') as integer) as payment_installments,
        cast(nullif(trim(payment_value), '') as decimal(12, 2)) as payment_value,

        -- 3. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
