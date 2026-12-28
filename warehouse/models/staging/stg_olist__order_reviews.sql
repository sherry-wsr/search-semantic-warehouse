-- =============================================================================
-- Model: stg_olist__order_reviews
-- Layer: Staging (stg)
-- Grain: 1 row per (review_id, order_id)
-- Primary Key: (review_id, order_id)
-- Partition / Incremental Key: review_creation_ts (评价问卷发送时间)
-- =============================================================================

with source as (
    select * from {{ source('olist_ods', 'ods_olist_order_reviews') }}
),

standardized as (
    select
        -- 1. 复合主键：Olist 中同一 review_id 可能跨多个拆单 order_id，单独 review_id 不唯一
        trim(review_id) as review_id,
        trim(order_id) as order_id,

        -- 2. 评分与评价文本（空字符串统一转 NULL）
        cast(nullif(trim(review_score), '') as integer) as review_score,
        nullif(trim(review_comment_title), '') as review_comment_title,
        nullif(trim(review_comment_message), '') as review_comment_message,

        -- 3. 评价问卷发送与用户回复时间
        cast(nullif(trim(review_creation_date), '') as timestamp) as review_creation_ts,
        cast(nullif(trim(review_answer_timestamp), '') as timestamp) as review_answer_ts,
        cast(cast(nullif(trim(review_creation_date), '') as timestamp) as date) as review_creation_date,

        -- 4. ODS 元数据
        _batch_id,
        _loaded_at
    from source
)

select * from standardized
