-- =============================================================================
-- Model: stg_syn_search__requests
-- Layer: Staging (stg) — [SYNTHETIC DATA] 合成搜索请求轻度标准化视图
-- Grain: 1 row per search_id (一次搜索请求)
-- Primary Key: search_id
-- Partition / Incremental Key: search_date (搜索日期)
-- =============================================================================

with source as (
    select * from {{ source('syn_search_ods', 'ods_syn_search_requests') }}
),

standardized as (
    select
        -- 1. 请求、会话与真实 Olist 客户标识
        trim(search_id) as search_id,
        trim(session_id) as session_id,
        trim(customer_id) as customer_id,

        -- 2. 搜索时间戳与派生日期
        cast(nullif(trim(search_timestamp), '') as timestamp) as search_ts,
        cast(cast(nullif(trim(search_timestamp), '') as timestamp) as date) as search_date,

        -- 3. 查询词、意图品类（英文）与召回结果数
        lower(trim(query_text)) as query_text,
        lower(trim(query_category_en)) as query_category_en,
        cast(nullif(trim(result_count), '') as integer) as result_count,
        lower(trim(device_type)) as device_type,

        -- 4. 显式合成数据标记与 ODS 批次审计字段
        (lower(trim(_is_synthetic)) = 'true') as is_synthetic,
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
