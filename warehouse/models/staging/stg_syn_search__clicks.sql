-- =============================================================================
-- Model: stg_syn_search__clicks
-- Layer: Staging (stg) — [SYNTHETIC DATA] 合成搜索点击明细轻度标准化视图
-- Grain: 1 row per click_id
-- Primary Key: click_id
-- Partition / Incremental Key: click_date
-- =============================================================================

with source as (
    select * from {{ source('syn_search_ods', 'ods_syn_search_clicks') }}
),

standardized as (
    select
        trim(click_id) as click_id,
        trim(search_id) as search_id,
        trim(product_id) as product_id,
        cast(nullif(trim(rank_position), '') as integer) as rank_position,
        cast(nullif(trim(click_timestamp), '') as timestamp) as click_ts,
        cast(cast(nullif(trim(click_timestamp), '') as timestamp) as date) as click_date,
        (lower(trim(_is_synthetic)) = 'true') as is_synthetic,
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
