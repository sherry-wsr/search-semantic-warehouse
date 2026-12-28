-- =============================================================================
-- Model: dwd_order_items
-- Layer: DWD (dwd schema) — 订单商品明细事实表（最细交易粒度）
-- Grain: 1 row per (order_id, order_item_id) — 一行一个订单商品项 (112,650 rows)
-- Primary Key: order_item_sk = md5(order_id || '|' || order_item_id)
-- Partition / Incremental Key: order_purchase_date (按日 delete+insert 分区覆盖，支持回溯补数)
-- Cleaning & Anomaly Strategy (只标记不删除，保持交易流水完整可对账):
--   1. 775 笔无商品项订单（多为 unavailable/canceled）不进入商品项粒度事实表，
--      在阶段 2 对账时会显式说明订单头与商品项粒度的差异；
--   2. 8 笔 delivered 订单缺失签收时间 -> is_missing_delivery_ts；
--   3. 1,359 笔订单交承运商时间早于支付审核时间 -> is_carrier_before_approved；
--   4. 23 笔订单客户签收时间早于交承运商时间 -> is_customer_before_carrier；
--   5. 383 条免运费商品项 (freight_value = 0) 属正常营销包邮 -> is_free_shipping（非异常）；
--   6. 通过 Point-in-Time 区间关联 dim_customers 获取下单当刻的历史客户代理键 customer_sk。
-- =============================================================================

{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key='order_purchase_date',
        on_schema_change='sync_all_columns'
    )
}}

with items as (
    select * from {{ ref('stg_olist__order_items') }}
),

orders as (
    select *
    from {{ ref('stg_olist__orders') }}
    -- 将增量/补数日期条件提前下推至订单头表，实现分区裁剪
    {{ incremental_date_filter('order_purchase_date') }}
),

customers_map as (
    select
        customer_id,
        customer_unique_id
    from {{ ref('stg_olist__customers') }}
),

-- SCD2 客户维度：用于关联下单时点生效的 customer_sk（回退到该客户首个版本以兜底同批次内早于末次改址的订单）
dim_cust as (
    select
        customer_sk,
        customer_unique_id,
        valid_from,
        valid_to,
        version_number
    from {{ ref('dim_customers') }}
),

base_joined as (
    select
        -- 1. 代理主键与业务复合键
        md5(i.order_id || '|' || cast(i.order_item_id as varchar)) as order_item_sk,
        i.order_id,
        i.order_item_id,

        -- 2. 一致性维度外键（含 dim_date.date_key 补全星型模型）
        cast(strftime(o.order_purchase_date, '%Y%m%d') as integer) as order_date_key,
        o.customer_id,
        cm.customer_unique_id,
        i.product_id,
        i.seller_id,

        -- 3. 订单状态与全链路时间
        o.order_status,
        o.order_purchase_date,
        o.order_purchase_ts,
        o.order_approved_ts,
        i.shipping_limit_ts,
        o.order_delivered_carrier_ts,
        o.order_delivered_customer_ts,
        o.order_estimated_delivery_ts,

        -- 4. 交易金额度量（保留 DECIMAL 精度）
        i.item_price,
        i.freight_value,
        cast(i.item_price + i.freight_value as decimal(12, 2)) as gross_item_amount,

        -- 5. 异常检测标记（不删行，下游 DWS 按口径决定是否过滤）
        (
            o.order_status = 'delivered'
            and o.order_delivered_customer_ts is null
        ) as is_missing_delivery_ts,
        (
            o.order_delivered_carrier_ts is not null
            and o.order_approved_ts is not null
            and o.order_delivered_carrier_ts < o.order_approved_ts
        ) as is_carrier_before_approved,
        (
            o.order_delivered_customer_ts is not null
            and o.order_delivered_carrier_ts is not null
            and o.order_delivered_customer_ts < o.order_delivered_carrier_ts
        ) as is_customer_before_carrier,
        (i.item_price <= 0 or i.freight_value < 0) as is_price_or_freight_anomaly,
        (i.freight_value = 0) as is_free_shipping,

        -- 6. 履约时效派生指标（仅在已签收且时间合法时计算，避免异常值污染均值）
        case
            when o.order_status = 'delivered'
                and o.order_delivered_customer_ts is not null
                and o.order_delivered_customer_ts >= o.order_purchase_ts
            then round(
                datediff('minute', o.order_purchase_ts, o.order_delivered_customer_ts) / 1440.0,
                2
            )
            else null
        end as delivery_days_actual,
        case
            when o.order_estimated_delivery_ts is not null
            then round(
                datediff('minute', o.order_purchase_ts, o.order_estimated_delivery_ts) / 1440.0,
                2
            )
            else null
        end as delivery_days_estimated,
        case
            when o.order_status = 'delivered'
                and o.order_delivered_customer_ts is not null
                and o.order_estimated_delivery_ts is not null
            then (o.order_delivered_customer_ts <= o.order_estimated_delivery_ts)
            else null
        end as is_delivered_on_time,

        i._batch_id,
        i._loaded_at
    from items as i
    inner join orders as o
        on i.order_id = o.order_id
    inner join customers_map as cm
        on o.customer_id = cm.customer_id
),

-- Point-in-Time 关联 SCD2 客户代理键：优先匹配 [valid_from, valid_to)，
-- 若同一半年批次内客户先改址后落库导致首单早于 valid_from，则回退至 version_number = 1。
with_scd_key as (
    select
        b.*,
        coalesce(pit.customer_sk, v1.customer_sk) as customer_sk,
        (
            b.is_missing_delivery_ts
            or b.is_carrier_before_approved
            or b.is_customer_before_carrier
            or b.is_price_or_freight_anomaly
        ) as has_any_anomaly
    from base_joined as b
    left join dim_cust as pit
        on b.customer_unique_id = pit.customer_unique_id
        and b.order_purchase_ts >= pit.valid_from
        and b.order_purchase_ts < pit.valid_to
    left join dim_cust as v1
        on b.customer_unique_id = v1.customer_unique_id
        and v1.version_number = 1
)

select * from with_scd_key
