-- =============================================================================
-- Custom Test: assert_dim_customers_scd2_integrity
-- Severity: error
-- Purpose:
--   验证 SCD2 客户拉链表 dim_customers 的时间链完整性：
--   1. 不存在 valid_from >= valid_to 的非法区间；
--   2. 同一 customer_unique_id 的相邻版本区间不重叠（next_valid_from >= valid_to）；
--   3. 每位 customer_unique_id 恰好只有 1 条 is_current = true 记录。
-- =============================================================================

with invalid_bounds as (
    select
        'invalid_interval' as issue_type,
        customer_unique_id
    from {{ ref('dim_customers') }}
    where valid_from >= valid_to
),

overlapping_chains as (
    select
        'overlapping_interval' as issue_type,
        customer_unique_id
    from (
        select
            customer_unique_id,
            valid_to,
            lead(valid_from) over (
                partition by customer_unique_id order by valid_from asc
            ) as next_valid_from
        from {{ ref('dim_customers') }}
    )
    where next_valid_from is not null and next_valid_from < valid_to
),

bad_current_counts as (
    select
        'invalid_current_count' as issue_type,
        customer_unique_id
    from {{ ref('dim_customers') }}
    group by 1, 2
    having sum(case when is_current then 1 else 0 end) != 1
)

select * from invalid_bounds
union all
select * from overlapping_chains
union all
select * from bad_current_counts
