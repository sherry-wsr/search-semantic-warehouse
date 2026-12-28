-- =============================================================================
-- Model: stg_olist__geolocation
-- Layer: Staging (stg)
-- Grain: 1 row per raw geolocation sample (1,000,163 rows; 同一邮编前缀存在多条重复坐标采样)
-- Primary Key: 无天然主键（在 intermediate 层 int_olist__geolocation_deduped 去重至邮编粒度）
-- Partition / Incremental Key: _loaded_at
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_geolocation') }}
),

standardized as (
    select
        -- 1. 5 位邮编前缀补零
        lpad(trim(geolocation_zip_code_prefix), 5, '0') as zip_code_prefix,

        -- 2. 经纬度转为 DOUBLE
        cast(nullif(trim(geolocation_lat), '') as double) as latitude,
        cast(nullif(trim(geolocation_lng), '') as double) as longitude,

        -- 3. 城市与州标准化
        lower(trim(geolocation_city)) as city,
        upper(trim(geolocation_state)) as state,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
