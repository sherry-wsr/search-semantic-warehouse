-- =============================================================================
-- Snapshot: snap_dim_customers
-- Layer: Snapshots (snapshots schema) — SCD Type 2 拉链表底表
-- Grain: 1 row per (customer_unique_id, dbt_valid_from)
-- Primary Key: dbt_scd_id
-- Strategy: check + updated_at
--   - 仅当地址三元组 (zip_code_prefix, city, state) 真实发生变化时才闭链并开新版本，
--     避免复购客户在同地址重复下单产生冗余版本；
--   - 使用真实订单业务时间 profile_updated_at 作为 dbt_valid_from / dbt_valid_to，
--     支持下游订单事实表进行历史时点关联（Point-in-Time Join）。
-- =============================================================================

{% snapshot snap_dim_customers %}

{{
    config(
        target_schema='snapshots',
        unique_key='customer_unique_id',
        strategy='check',
        check_cols=[
            'customer_zip_code_prefix',
            'customer_city',
            'customer_state'
        ],
        updated_at='profile_updated_at'
    )
}}

select
    customer_unique_id,
    customer_zip_code_prefix,
    customer_city,
    customer_state,
    profile_updated_at
from {{ ref('int_olist__customer_profile_snapshot_src') }}

{% endsnapshot %}
