-- =============================================================================
-- Model: stg_olist__customers
-- Layer: Staging (stg) — 轻度标准化视图，直接承接 ODS
-- Grain: 1 row per customer_id（Olist 中每笔订单生成一个 customer_id，映射至真实自然人 customer_unique_id）
-- Primary Key: customer_id
-- Partition / Incremental Key: _loaded_at (ODS 批次加载时间)
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_customers') }}
),

standardized as (
    select
        -- 1. 主键与自然人标识：去除首尾空白
        trim(customer_id) as customer_id,
        trim(customer_unique_id) as customer_unique_id,

        -- 2. 巴西 5 位邮编前缀：显式左侧补零，避免 01xxx 等圣保罗邮编丢失前导零
        lpad(trim(customer_zip_code_prefix), 5, '0') as customer_zip_code_prefix,

        -- 3. 城市与州编码标准化：城市统一小写去空格，州代码统一两位大写
        lower(trim(customer_city)) as customer_city,
        upper(trim(customer_state)) as customer_state,

        -- 4. 透传 ODS 批次审计字段，保持血缘可回溯
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
