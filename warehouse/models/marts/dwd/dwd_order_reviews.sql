-- =============================================================================
-- Model: dwd_order_reviews
-- Layer: DWD (dwd schema) — 订单评价事实表
-- Grain: 1 row per (review_id, order_id) (99,224 rows)
-- Primary Key: order_review_sk = md5(review_id || '|' || order_id)
-- Partition / Incremental Key: review_creation_date (按评价创建日期 delete+insert 分区覆盖)
-- Cleaning & Deduplication Rationale (Olist 经典陷阱):
--   1. 原始表共 99,224 行，但 distinct review_id 仅 98,410 个（存在 814 条多订单共享同一 review_id），
--      因此真实主键必须是 (review_id, order_id) 而非单独 review_id；
--   2. 同一 order_id 也可能对应多条评价（distinct order_id 为 98,673，多出 551 条重复评价），
--      直接按 order_id 关联会导致订单扇出；故新增 is_latest_order_review 标记（按回复时间取最新 1 条），
--      供下游订单级分析安全去重，同时保留全量评价记录以支持评价域明细回溯。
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
    select * from {{ ref('stg_olist__order_reviews') }}
),

orders as (
    select
        order_id,
        customer_id,
        order_status,
        order_purchase_date,
        order_purchase_ts
    from {{ ref('stg_olist__orders') }}
),

customers_map as (
    select
        customer_id,
        customer_unique_id
    from {{ ref('stg_olist__customers') }}
),

-- 统计同一 review_id 关联的订单数 & 同一 order_id 下的评价序号
windowed as (
    select
        r.*,
        count(*) over (partition by r.review_id) as review_id_order_count,
        row_number() over (
            partition by r.order_id
            order by
                r.review_answer_ts desc nulls last,
                r.review_creation_ts desc nulls last,
                r.review_id desc
        ) as order_review_seq
    from reviews as r
),

final as (
    select
        -- 1. 代理主键与复合业务主键
        md5(w.review_id || '|' || w.order_id) as order_review_sk,
        w.review_id,
        w.order_id,

        -- 2. 订单、客户与日期外键（同时关联下单日期与评价创建日期维度）
        cast(strftime(o.order_purchase_date, '%Y%m%d') as integer) as order_date_key,
        cast(strftime(w.review_creation_date, '%Y%m%d') as integer) as review_date_key,
        o.customer_id,
        cm.customer_unique_id,
        o.order_status,
        o.order_purchase_date,

        -- 3. 评价度量与文本标记
        w.review_score,
        w.review_comment_title,
        w.review_comment_message,
        (
            w.review_comment_title is not null
            or w.review_comment_message is not null
        ) as has_comment_text,

        -- 4. 评价时间与响应时长（小时）
        w.review_creation_date,
        w.review_creation_ts,
        w.review_answer_ts,
        case
            when w.review_creation_ts is not null
                and w.review_answer_ts is not null
                and w.review_answer_ts >= w.review_creation_ts
            then round(datediff('minute', w.review_creation_ts, w.review_answer_ts) / 60.0, 2)
            else null
        end as review_response_hours,

        -- 5. 去重与多对多关系标记（解决 Olist review_id 跨单共享 & 单订单多评价问题）
        w.review_id_order_count,
        (w.review_id_order_count > 1) as is_shared_review_id,
        w.order_review_seq,
        (w.order_review_seq = 1) as is_latest_order_review,

        -- 6. 异常标记
        (
            w.review_answer_ts is not null
            and w.review_creation_ts is not null
            and w.review_answer_ts < w.review_creation_ts
        ) as is_invalid_review_ts_seq,
        (
            w.review_score is null
            or w.review_score not between 1 and 5
        ) as is_invalid_review_score,
        (
            (
                w.review_answer_ts is not null
                and w.review_creation_ts is not null
                and w.review_answer_ts < w.review_creation_ts
            )
            or w.review_score is null
            or w.review_score not between 1 and 5
        ) as has_any_anomaly,

        w._batch_id,
        w._loaded_at
    from windowed as w
    inner join orders as o
        on w.order_id = o.order_id
    inner join customers_map as cm
        on o.customer_id = cm.customer_id
)

select *
from final
-- 在窗口函数（跨单共享 review_id 与同单最新评价排序）计算完成后，再按评价创建日期分区裁剪写回，
-- 确保增量跑批时窗口排序不被局部时间切片截断。
{{ incremental_date_filter('review_creation_date') }}
