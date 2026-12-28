-- =============================================================================
-- Model: int_olist__geolocation_deduped
-- Layer: Intermediate (ephemeral)
-- Grain: 1 row per zip_code_prefix（从 1,000,163 条原始采样去重至 ~19,015 条唯一邮编）
-- Primary Key: zip_code_prefix
-- Cleaning Rationale:
--   1. 原始 geolocation 存在 52 倍重复采样，直接关联客户/卖家会导致严重的笛卡尔积膨胀；
--   2. 剔除巴西国境经纬度范围外的 31 条明显漂移坐标（lat ∈ [-34, 5.5], lng ∈ [-74, -32]）；
--   3. 使用 MEDIAN 而非 AVG 计算邮编质心，防止单点异常坐标拉偏结果。
-- =============================================================================

with valid_brazil_geo as (
    select
        zip_code_prefix,
        latitude,
        longitude,
        city,
        state
    from {{ ref('stg_olist__geolocation') }}
    where
        -- 巴西领土大致经纬度边界：过滤掉落在欧洲/北美等地的 31 条异常采样
        latitude between -34.0 and 5.5
        and longitude between -74.0 and -32.0
),

-- 每个邮编下可能存在大小写/重音差异的城市拼写，取出现频次最高的城市与州作为标准代表
city_state_mode as (
    select
        zip_code_prefix,
        city as geo_city,
        state as geo_state,
        row_number() over (
            partition by zip_code_prefix
            order by count(*) desc, city asc, state asc
        ) as rn
    from valid_brazil_geo
    group by 1, 2, 3
),

coords_centroid as (
    select
        zip_code_prefix,
        median(latitude) as centroid_lat,
        median(longitude) as centroid_lng,
        count(*) as raw_sample_count
    from valid_brazil_geo
    group by 1
)

select
    c.zip_code_prefix,
    c.centroid_lat,
    c.centroid_lng,
    m.geo_city,
    m.geo_state,
    c.raw_sample_count
from coords_centroid as c
inner join city_state_mode as m
    on c.zip_code_prefix = m.zip_code_prefix
    and m.rn = 1
