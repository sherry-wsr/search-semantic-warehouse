-- =============================================================================
-- Model: stg_olist__sellers
-- Layer: Staging (stg)
-- Grain: 1 row per seller_id
-- Primary Key: seller_id
-- Partition / Incremental Key: _loaded_at (维度全量快照)
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_sellers') }}
),

standardized as (
    select
        -- 1. 卖家主键
        trim(seller_id) as seller_id,

        -- 2. 5 位邮编前缀补零，与 customers/geolocation 保持完全一致的连接键格式
        lpad(trim(seller_zip_code_prefix), 5, '0') as seller_zip_code_prefix,

        -- 3. 城市与州编码标准化
        lower(trim(seller_city)) as seller_city,
        upper(trim(seller_state)) as seller_state,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
