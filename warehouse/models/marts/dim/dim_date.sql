-- =============================================================================
-- Model: dim_date
-- Layer: DIM (dim schema) — 一致性日期维度表（补全 Kimball 星型模型）
-- Grain: 1 row per calendar date (2016-01-01 ~ 2019-12-31, 共 1,461 天)
-- Primary Key: date_key (INTEGER, 格式 YYYYMMDD，如 20171124)
-- Partition / Incremental Key: 无（静态日历维度，全量构建）
-- Purpose:
--   为 DWD/DWS/ADS 事实表提供统一日历外键与时间属性（年/季/月/周/周末/巴西黑五周），
--   保证交易域、履约域、评价域及阶段 3 搜索域共享完全一致的日期口径。
-- =============================================================================

with date_spine as (
    select
        cast(d as date) as full_date
    from generate_series(date '2016-01-01', date '2019-12-31', interval 1 day) as t(d)
),

enriched as (
    select
        -- 1. 整型代理主键 YYYYMMDD（数仓标准日期维度键，存储紧凑且天然有序）
        cast(strftime(full_date, '%Y%m%d') as integer) as date_key,
        full_date,

        -- 2. 年/季/月/周层级属性
        cast(extract(year from full_date) as integer) as year,
        cast(extract(quarter from full_date) as integer) as quarter,
        strftime(full_date, '%Y') || '-Q' || cast(extract(quarter from full_date) as varchar) as year_quarter,
        cast(extract(month from full_date) as integer) as month,
        strftime(full_date, '%B') as month_name,
        strftime(full_date, '%Y-%m') as year_month,
        cast(extract(week from full_date) as integer) as week_of_year,
        cast(extract(day from full_date) as integer) as day_of_month,
        -- ISO 星期：1=Monday .. 7=Sunday
        cast(extract(isodow from full_date) as integer) as day_of_week,
        strftime(full_date, '%A') as day_name,

        -- 3. 常用日历标记位
        (extract(isodow from full_date) in (6, 7)) as is_weekend,
        (extract(day from full_date) = 1) as is_month_start,
        (full_date = last_day(full_date)) as is_month_end,

        -- 4. 巴西电商关键大促窗口：11 月第 4 个周五前后（2016-11-25, 2017-11-24, 2018-11-23）
        (
            full_date between date '2016-11-21' and date '2016-11-27'
            or full_date between date '2017-11-20' and date '2017-11-26'
            or full_date between date '2018-11-19' and date '2018-11-25'
        ) as is_brazil_black_friday_week
    from date_spine
)

select * from enriched
