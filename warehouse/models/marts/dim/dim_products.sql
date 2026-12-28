-- =============================================================================
-- Model: dim_products
-- Layer: DIM (dim schema) — SCD Type 1 全量商品维度表
-- Grain: 1 row per product_id (32,951 rows)
-- Primary Key: product_id
-- Partition / Incremental Key: _loaded_at (全量快照覆写；Olist 源表不含商品属性变更流水)
-- Cleaning Rationale:
--   1. 610 个商品缺失葡语类目 -> 统一填充 'unknown' 并打标 is_category_missing；
--   2. 2 个葡语类目（13 个商品：portateis_cozinha_e_preparadores_de_alimentos、pc_gamer）
--      在官方翻译表中缺失 -> 显式补充标准英文译名并打标 is_translation_fallback；
--   3. 2 个商品重量为空、4 个商品重量为 0g -> 不删记录，打标 has_invalid_physical_dims。
-- =============================================================================

with products as (
    select * from {{ ref('stg_olist__products') }}
),

translations as (
    select * from {{ ref('stg_olist__product_category_translation') }}
),

enriched as (
    select
        p.product_id,

        -- 1. 类目标准化（葡语原始类目 + 英文一致类目）
        coalesce(p.product_category_name_pt, 'unknown') as category_name_pt,
        case
            when p.product_category_name_pt is null then 'unknown'
            when t.product_category_name_en is not null then t.product_category_name_en
            -- 官方翻译表遗漏的 2 个真实类目（共 13 个 SKU）显式映射，避免归入 unknown 掩盖业务需求
            when p.product_category_name_pt = 'portateis_cozinha_e_preparadores_de_alimentos'
                then 'portable_kitchen_food_preparers'
            when p.product_category_name_pt = 'pc_gamer'
                then 'pc_gamer'
            else p.product_category_name_pt
        end as category_name_en,

        -- 2. 商品内容与物理属性
        p.product_name_length,
        p.product_description_length,
        p.product_photos_qty,
        p.product_weight_g,
        p.product_length_cm,
        p.product_height_cm,
        p.product_width_cm,
        case
            when p.product_length_cm > 0
                and p.product_height_cm > 0
                and p.product_width_cm > 0
            then p.product_length_cm * p.product_height_cm * p.product_width_cm
            else null
        end as product_volume_cm3,

        -- 3. 数据质量标记位（保留问题商品，透明暴露给下游）
        (p.product_category_name_pt is null) as is_category_missing,
        (
            p.product_category_name_pt is not null
            and t.product_category_name_en is null
        ) as is_translation_fallback,
        (
            p.product_weight_g is null
            or p.product_weight_g <= 0
            or p.product_length_cm is null
            or p.product_length_cm <= 0
            or p.product_height_cm is null
            or p.product_height_cm <= 0
            or p.product_width_cm is null
            or p.product_width_cm <= 0
        ) as has_invalid_physical_dims,

        -- 4. 审计字段
        p._batch_id,
        p._loaded_at
    from products as p
    left join translations as t
        on p.product_category_name_pt = t.product_category_name_pt
)

select * from enriched
