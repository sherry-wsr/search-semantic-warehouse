-- =============================================================================
-- Model: stg_syn_search__impressions
-- Layer: Staging (stg) — [SYNTHETIC DATA] 合成搜索曝光坑位轻度标准化视图
-- Grain: 1 row per (search_id, rank_position)
-- Primary Key: (search_id, rank_position)
-- Partition / Incremental Key: _loaded_at
-- =============================================================================

with source as (
    select * from {{ source('syn_search_ods', 'ods_syn_search_impressions') }}
),

standardized as (
    select
        trim(search_id) as search_id,
        trim(product_id) as product_id,
        cast(nullif(trim(rank_position), '') as integer) as rank_position,
        (lower(trim(_is_synthetic)) = 'true') as is_synthetic,
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
