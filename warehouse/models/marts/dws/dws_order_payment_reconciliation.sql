-- =============================================================================
-- Model: dws_order_payment_reconciliation
-- Layer: DWS (dws schema) — 订单商品金额 vs 支付实付金额财务勾稽对账表
-- Grain: 1 row per order_id (覆盖全量 99,441 笔订单头，含 775 笔无商品项订单与 1 笔无支付订单)
-- Primary Key: order_id
-- Partition / Incremental Key: order_purchase_date (全量重算对账底表，保障财务勾稽全局一致)
-- Purpose:
--   将交易商品流水 (price + freight_value) 与支付流水 (payment_value) 在订单粒度逐笔核对，
--   将差异分类归因（精确一致 / 1 BRL 内舍入差 / 无商品项订单 / 缺支付订单 / 支付溢价 / 支付不足），
--   支撑自定义 dbt ERROR 阈值门禁与 WARN 级差异告警。
-- =============================================================================

with orders as (
    select
        order_id,
        cast(strftime(order_purchase_date, '%Y%m%d') as integer) as order_date_key,
        order_purchase_date,
        order_status
    from {{ ref('stg_olist__orders') }}
),

item_totals as (
    select
        order_id,
        count(*) as item_count,
        cast(sum(item_price) as decimal(12, 2)) as items_price_amount,
        cast(sum(freight_value) as decimal(12, 2)) as items_freight_amount,
        cast(sum(gross_item_amount) as decimal(12, 2)) as items_gross_amount
    from {{ ref('dwd_order_items') }}
    group by 1
),

payment_totals as (
    select
        order_id,
        count(*) as payment_split_count,
        cast(sum(payment_value) as decimal(12, 2)) as payment_total_amount
    from {{ ref('dwd_order_payments') }}
    group by 1
),

reconciled as (
    select
        o.order_id,
        o.order_date_key,
        o.order_purchase_date,
        o.order_status,

        coalesce(i.item_count, 0) as item_count,
        coalesce(p.payment_split_count, 0) as payment_split_count,
        coalesce(i.items_price_amount, cast(0 as decimal(12, 2))) as items_price_amount,
        coalesce(i.items_freight_amount, cast(0 as decimal(12, 2))) as items_freight_amount,
        coalesce(i.items_gross_amount, cast(0 as decimal(12, 2))) as items_gross_amount,
        coalesce(p.payment_total_amount, cast(0 as decimal(12, 2))) as payment_total_amount,

        -- 差额 = 实付总额 - (商品价 + 运费)
        cast(
            coalesce(p.payment_total_amount, 0) - coalesce(i.items_gross_amount, 0)
            as decimal(12, 2)
        ) as amount_diff,
        cast(
            abs(coalesce(p.payment_total_amount, 0) - coalesce(i.items_gross_amount, 0))
            as decimal(12, 2)
        ) as abs_amount_diff,

        (i.order_id is not null) as has_items,
        (p.order_id is not null) as has_payments
    from orders as o
    left join item_totals as i
        on o.order_id = i.order_id
    left join payment_totals as p
        on o.order_id = p.order_id
)

select
    *,
    case
        when not has_items and has_payments then 'no_items_has_payment'
        when has_items and not has_payments then 'has_items_no_payment'
        when not has_items and not has_payments then 'no_items_no_payment'
        when abs_amount_diff <= 0.01 then 'exact_match_within_1cent'
        when abs_amount_diff <= 1.00 then 'minor_rounding_1cent_to_1brl'
        when amount_diff > 1.00 then 'pay_gt_items_over_1brl'
        else 'pay_lt_items_over_1brl'
    end as reconciliation_bucket,
    (has_items and has_payments and abs_amount_diff <= 0.01) as is_reconciled
from reconciled
