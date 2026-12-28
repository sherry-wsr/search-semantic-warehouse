-- =============================================================================
-- Model: dws_review_daily
-- Layer: DWS (dws schema) — 评价域日度轻度汇总表
-- Grain: 1 row per review_creation_date
-- Primary Key: review_creation_date (与 review_date_key 一一对应)
-- Partition / Incremental Key: review_creation_date (delete+insert 按日覆盖)
-- Design Note:
--   使用 dwd_order_reviews.is_latest_order_review = true 过滤同一订单的多次重复评价，
--   确保评分分布按“每笔订单最新评价”统计不膨胀；同时保留 raw_review_row_count 便于审计。
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='review_creation_date',
        on_schema_change='sync_all_columns'
    )
}}

with reviews as (
    select *
    from {{ ref('dwd_order_reviews') }}
    {{ incremental_date_filter('review_creation_date') }}
),

daily_agg as (
    select
        review_date_key,
        review_creation_date,

        -- 原始评价行数 vs 按订单去重后的已评订单数
        count(*) as raw_review_row_count,
        count(case when is_latest_order_review then 1 end) as reviewed_order_count,

        -- 1~5 星评分分布（基于 is_latest_order_review 防止单订单重复评价扭曲分布）
        round(avg(case when is_latest_order_review then review_score end), 3) as avg_review_score,
        count(case when is_latest_order_review and review_score = 1 then 1 end) as score_1_count,
        count(case when is_latest_order_review and review_score = 2 then 1 end) as score_2_count,
        count(case when is_latest_order_review and review_score = 3 then 1 end) as score_3_count,
        count(case when is_latest_order_review and review_score = 4 then 1 end) as score_4_count,
        count(case when is_latest_order_review and review_score = 5 then 1 end) as score_5_count,

        -- 好评（4~5 星）、差评（1~2 星）与带文本评论数
        count(case when is_latest_order_review and review_score >= 4 then 1 end) as positive_review_count,
        count(case when is_latest_order_review and review_score <= 2 then 1 end) as negative_review_count,
        count(case when is_latest_order_review and has_comment_text then 1 end) as commented_review_count,
        round(avg(case when is_latest_order_review then review_response_hours end), 2) as avg_response_hours
    from reviews
    group by 1, 2
)

select
    review_date_key,
    review_creation_date,
    raw_review_row_count,
    reviewed_order_count,
    avg_review_score,
    score_1_count,
    score_2_count,
    score_3_count,
    score_4_count,
    score_5_count,
    positive_review_count,
    negative_review_count,
    case
        when reviewed_order_count > 0
        then round(cast(positive_review_count as double) / reviewed_order_count, 4)
        else null
    end as positive_review_rate,
    case
        when reviewed_order_count > 0
        then round(cast(negative_review_count as double) / reviewed_order_count, 4)
        else null
    end as negative_review_rate,
    case
        when reviewed_order_count > 0
        then round(cast(commented_review_count as double) / reviewed_order_count, 4)
        else null
    end as comment_rate,
    avg_response_hours
from daily_agg
