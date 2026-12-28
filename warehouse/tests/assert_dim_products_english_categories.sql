-- =============================================================================
-- Custom Test: assert_dim_products_english_categories
-- Severity: error
-- Purpose:
--   验证 dim_products.category_name_en 100% 完成英文标准化：
--   1. 不允许为 NULL 或空字符串；
--   2. 不允许残留未翻译的葡语长类目或非 ASCII 重音字符。
-- =============================================================================

select
    product_id,
    category_name_pt,
    category_name_en
from {{ ref('dim_products') }}
where
    category_name_en is null
    or trim(category_name_en) = ''
    -- 检查是否残留葡语重音字符或非标准英文标识符（仅允许小写字母、数字、下划线）
    or not regexp_matches(category_name_en, '^[a-z0-9_]+$')
    -- 明确检查官方翻译表遗漏的那两个葡语原始类目是否已翻译（pc_gamer 英文同形，另一个必须已映射）
    or category_name_en = 'portateis_cozinha_e_preparadores_de_alimentos'
