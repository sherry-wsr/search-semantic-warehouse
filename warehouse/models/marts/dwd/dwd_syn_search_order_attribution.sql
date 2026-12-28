-- =============================================================================
-- Model: dwd_syn_search_order_attribution
-- Layer: DWD (dwd schema) — [SYNTHETIC SEARCH x REAL OLIST] 搜索点击→下单 24h Last-Click 归因事实表
-- Grain: 1 row per search-attributed order_item_sk (每条有效订单商品项最多归因 1 次点击)
-- Primary Key: order_item_sk (unique 测试从数学上保证搜索贡献 GMV 零重复归因)
-- Partition / Incremental Key: order_purchase_date (全量重算或按日归因，保障跨日 24h 窗口完整)
-- Attribution Rule:
--   1. 仅对有效订单 (order_status NOT IN ('canceled', 'unavailable')) 执行归因；
--   2. 严格匹配同一自然人 (customer_unique_id) 与同一商品 (product_id)；
--   3. 点击时间必须严格早于下单时间且落在 24 小时归因窗口内：
--      order_purchase_ts - INTERVAL '24 hour' <= click_ts <= order_purchase_ts；
--   4. 若 24h 内存在多次点击，按 click_ts DESC 取最近一次点击（Last-Click 模型）。
-- =============================================================================

with valid_order_items as (
    select
        i.order_item_sk,
        i.order_id,
        i.order_item_id,
        i.order_date_key,
        i.order_purchase_date,
        i.order_purchase_ts,
        i.customer_id,
        i.customer_unique_id,
        i.customer_sk,
        i.product_id,
        p.category_name_en,
        i.item_price,
        i.freight_value,
        i.gross_item_amount
    from {{ ref('dwd_order_items') }} as i
    inner join {{ ref('dim_products') }} as p
        on i.product_id = p.product_id
    where i.order_status not in ('canceled', 'unavailable')
),

-- 关联合成搜索点击、搜索请求与自然人标识 customer_unique_id
search_clicks_enriched as (
    select
        c.click_id,
        c.search_id,
        r.session_id,
        r.customer_id as search_customer_id,
        cm.customer_unique_id,
        c.product_id,
        c.rank_position as clicked_rank_position,
        r.search_date,
        cast(strftime(r.search_date, '%Y%m%d') as integer) as search_date_key,
        r.search_ts,
        r.query_category_en,
        r.device_type,
        c.click_ts,
        c.is_synthetic
    from {{ ref('stg_syn_search__clicks') }} as c
    inner join {{ ref('stg_syn_search__requests') }} as r
        on c.search_id = r.search_id
    inner join {{ ref('stg_olist__customers') }} as cm
        on r.customer_id = cm.customer_id
),

-- 候选匹配：自然人 + 商品一致，且点击落在下单前 [0, 24h] 归因窗口内
candidate_matches as (
    select
        oi.order_item_sk,
        oi.order_id,
        oi.order_item_id,
        oi.order_date_key,
        oi.order_purchase_date,
        oi.order_purchase_ts,
        oi.customer_unique_id,
        oi.customer_sk,
        oi.product_id,
        oi.category_name_en,
        oi.item_price,
        oi.freight_value,
        oi.gross_item_amount,

        sc.search_id,
        sc.session_id,
        sc.search_date_key,
        sc.search_date,
        sc.search_ts,
        sc.query_category_en,
        sc.device_type,
        sc.click_id,
        sc.click_ts,
        sc.clicked_rank_position,
        round(datediff('second', sc.click_ts, oi.order_purchase_ts) / 60.0, 2) as click_to_order_minutes,
        sc.is_synthetic,

        -- Last-Click 排序：距离下单最近的一次搜索点击胜出
        row_number() over (
            partition by oi.order_item_sk
            order by sc.click_ts desc, sc.click_id desc
        ) as last_click_rn
    from valid_order_items as oi
    inner join search_clicks_enriched as sc
        on oi.customer_unique_id = sc.customer_unique_id
        and oi.product_id = sc.product_id
        and sc.click_ts <= oi.order_purchase_ts
        and sc.click_ts >= oi.order_purchase_ts - interval '24 hour'
)

select
    order_item_sk,
    order_id,
    order_item_id,
    order_date_key,
    order_purchase_date,
    order_purchase_ts,
    customer_unique_id,
    customer_sk,
    product_id,
    category_name_en,
    item_price,
    freight_value,
    gross_item_amount,
    search_id,
    session_id,
    search_date_key,
    search_date,
    search_ts,
    query_category_en,
    device_type,
    click_id,
    click_ts,
    clicked_rank_position,
    click_to_order_minutes,
    is_synthetic
from candidate_matches
where last_click_rn = 1
