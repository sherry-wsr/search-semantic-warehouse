-- =============================================================================
-- Model: stg_olist__product_category_translation
-- Layer: Staging (stg)
-- Grain: 1 row per product_category_name_pt
-- Primary Key: product_category_name_pt
-- Partition / Incremental Key: _loaded_at
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_product_category_translation') }}
),

standardized as (
    select
        lower(trim(product_category_name)) as product_category_name_pt,
        lower(trim(product_category_name_english)) as product_category_name_en,
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
