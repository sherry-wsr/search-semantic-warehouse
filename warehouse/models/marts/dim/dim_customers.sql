-- =============================================================================
-- Model: dim_customers
-- Layer: DIM (dim schema) — SCD Type 2 客户拉链维度表
-- Grain: 1 row per customer_unique_id per address validity period (customer_sk)
-- Primary Key: customer_sk (= dbt_scd_id)
-- Natural Key: customer_unique_id (在 is_current = true 下唯一，共 96,096 位自然人)
-- Partition / Incremental Key: valid_from (SCD2 版本生效时间)
-- =============================================================================

with scd_source as (
    select
        dbt_scd_id as customer_sk,
        customer_unique_id,
        customer_zip_code_prefix,
        customer_city,
        customer_state,
        dbt_valid_from as valid_from,
        -- 当前有效版本用极大时间 '9999-12-31 23:59:59' 填充，方便下游直接做 BETWEEN / 半开区间关联
        coalesce(dbt_valid_to, timestamp '9999-12-31 23:59:59') as valid_to,
        (dbt_valid_to is null) as is_current,
        row_number() over (
            partition by customer_unique_id
            order by dbt_valid_from asc
        ) as version_number
    from {{ ref('snap_dim_customers') }}
),

geo as (
    select * from {{ ref('int_olist__geolocation_deduped') }}
),

enriched as (
    select
        s.customer_sk,
        s.customer_unique_id,
        s.customer_zip_code_prefix,
        s.customer_city,
        s.customer_state,

        -- 巴西官方五大地理大区（IBGE 标准），支撑阶段 2 地区销售分析
        case
            when s.customer_state in ('SP', 'RJ', 'MG', 'ES') then 'Southeast'
            when s.customer_state in ('PR', 'SC', 'RS') then 'South'
            when s.customer_state in ('BA', 'PE', 'CE', 'RN', 'PB', 'AL', 'SE', 'PI', 'MA') then 'Northeast'
            when s.customer_state in ('DF', 'GO', 'MT', 'MS') then 'Center-West'
            when s.customer_state in ('AM', 'PA', 'RO', 'RR', 'AC', 'AP', 'TO') then 'North'
            else 'Unknown'
        end as customer_region,

        -- 关联去重后的邮编质心经纬度（278 条客户邮编在 geolocation 表中缺失，采用 LEFT JOIN 保留完整维度）
        g.centroid_lat as customer_lat,
        g.centroid_lng as customer_lng,
        (g.zip_code_prefix is not null) as has_geo_coordinates,

        -- SCD2 拉链有效区间与版本字段
        s.valid_from,
        s.valid_to,
        s.is_current,
        s.version_number
    from scd_source as s
    left join geo as g
        on s.customer_zip_code_prefix = g.zip_code_prefix
)

select * from enriched
