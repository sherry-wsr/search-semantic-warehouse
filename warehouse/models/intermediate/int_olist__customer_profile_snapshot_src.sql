-- =============================================================================
-- Model: int_olist__customer_profile_snapshot_src
-- Layer: Intermediate (ephemeral)
-- Grain: 1 row per customer_unique_id (as of var('snapshot_cutoff_ts'))
-- Primary Key: customer_unique_id
-- Purpose:
--   为 dbt snapshot (`snap_dim_customers`) 提供按业务时间切片的客户地址档案。
--   Olist 原始数据没有独立的“用户改址流水表”，但复购客户在每笔新订单中会携带当次收货地址。
--   通过按半年/年度时间截点 `snapshot_cutoff_ts` 依次回放，可基于 100% 真实数据触发 SCD2 拉链。
-- =============================================================================

with customer_orders as (
    select
        c.customer_unique_id,
        c.customer_zip_code_prefix,
        c.customer_city,
        c.customer_state,
        o.order_id,
        o.order_purchase_ts
    from {{ ref('stg_olist__customers') }} as c
    inner join {{ ref('stg_olist__orders') }} as o
        on c.customer_id = o.customer_id
    where o.order_purchase_ts < cast('{{ var("snapshot_cutoff_ts") }}' as timestamp)
),

-- 标记每次地址相对上一笔订单是否发生变化，用于界定“当前地址段的起始生效时间”
ordered_events as (
    select
        *,
        case
            when lag(customer_zip_code_prefix) over (
                partition by customer_unique_id order by order_purchase_ts asc, order_id asc
            ) is distinct from customer_zip_code_prefix
            or lag(customer_city) over (
                partition by customer_unique_id order by order_purchase_ts asc, order_id asc
            ) is distinct from customer_city
            or lag(customer_state) over (
                partition by customer_unique_id order by order_purchase_ts asc, order_id asc
            ) is distinct from customer_state
            then 1 else 0
        end as is_addr_change
    from customer_orders
),

-- 通过累加变更标记为连续相同地址段分配 spell_id
address_spells as (
    select
        *,
        sum(is_addr_change) over (
            partition by customer_unique_id
            order by order_purchase_ts asc, order_id asc
            rows between unbounded preceding and current row
        ) as address_spell_id
    from ordered_events
),

-- 计算每个连续地址段的最早订单时间（作为该版本的真实业务生效时间 profile_updated_at）
spell_bounds as (
    select
        customer_unique_id,
        address_spell_id,
        min(order_purchase_ts) as spell_start_ts,
        max(order_purchase_ts) as spell_last_order_ts
    from address_spells
    group by 1, 2
),

-- 取截至 snapshot_cutoff_ts 时的最新地址状态（每自然人 1 行）
latest_per_customer as (
    select
        a.customer_unique_id,
        a.customer_zip_code_prefix,
        a.customer_city,
        a.customer_state,
        b.spell_start_ts as profile_updated_at,
        row_number() over (
            partition by a.customer_unique_id
            order by a.order_purchase_ts desc, a.order_id desc
        ) as rn
    from address_spells as a
    inner join spell_bounds as b
        on a.customer_unique_id = b.customer_unique_id
        and a.address_spell_id = b.address_spell_id
)

select
    customer_unique_id,
    customer_zip_code_prefix,
    customer_city,
    customer_state,
    profile_updated_at
from latest_per_customer
where rn = 1
