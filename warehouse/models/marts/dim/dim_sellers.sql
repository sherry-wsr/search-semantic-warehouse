-- =============================================================================
-- Model: dim_sellers
-- Layer: DIM (dim schema) — SCD Type 1 全量卖家维度表
-- Grain: 1 row per seller_id (3,095 rows)
-- Primary Key: seller_id
-- Partition / Incremental Key: _loaded_at (全量快照覆写)
-- Cleaning Rationale:
--   1. 通过 int_olist__geolocation_deduped 关联巴西邮编质心，避免 100 万行地理表直接 join 造成扇出；
--   2. 7 位卖家的邮编在 geolocation 表中不存在，使用 LEFT JOIN 保留全部卖家并打标 has_geo_coordinates。
-- =============================================================================

with sellers as (
    select * from {{ ref('stg_olist__sellers') }}
),

geo as (
    select * from {{ ref('int_olist__geolocation_deduped') }}
),

enriched as (
    select
        s.seller_id,
        s.seller_zip_code_prefix,
        s.seller_city,
        s.seller_state,

        -- 巴西五大地理大区（与 dim_customers 保持一致性维度定义）
        case
            when s.seller_state in ('SP', 'RJ', 'MG', 'ES') then 'Southeast'
            when s.seller_state in ('PR', 'SC', 'RS') then 'South'
            when s.seller_state in ('BA', 'PE', 'CE', 'RN', 'PB', 'AL', 'SE', 'PI', 'MA') then 'Northeast'
            when s.seller_state in ('DF', 'GO', 'MT', 'MS') then 'Center-West'
            when s.seller_state in ('AM', 'PA', 'RO', 'RR', 'AC', 'AP', 'TO') then 'North'
            else 'Unknown'
        end as seller_region,

        g.centroid_lat as seller_lat,
        g.centroid_lng as seller_lng,
        (g.zip_code_prefix is not null) as has_geo_coordinates,

        s._batch_id,
        s._loaded_at
    from sellers as s
    left join geo as g
        on s.seller_zip_code_prefix = g.zip_code_prefix
)

select * from enriched
