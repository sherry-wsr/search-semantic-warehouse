-- =============================================================================
-- Model: stg_olist__products
-- Layer: Staging (stg)
-- Grain: 1 row per product_id
-- Primary Key: product_id
-- Partition / Incremental Key: _loaded_at (维度全量快照)
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_products') }}
),

standardized as (
    select
        -- 1. 商品主键与葡语类目
        trim(product_id) as product_id,
        nullif(lower(trim(product_category_name)), '') as product_category_name_pt,

        -- 2. 修正源表拼写错误：product_name_lenght -> product_name_length, product_description_lenght -> product_description_length
        cast(nullif(trim(product_name_lenght), '') as integer) as product_name_length,
        cast(nullif(trim(product_description_lenght), '') as integer) as product_description_length,
        cast(nullif(trim(product_photos_qty), '') as integer) as product_photos_qty,

        -- 3. 商品物理规格（重量与长宽高）
        cast(nullif(trim(product_weight_g), '') as integer) as product_weight_g,
        cast(nullif(trim(product_length_cm), '') as integer) as product_length_cm,
        cast(nullif(trim(product_height_cm), '') as integer) as product_height_cm,
        cast(nullif(trim(product_width_cm), '') as integer) as product_width_cm,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
