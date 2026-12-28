-- =============================================================================
-- Custom Test: assert_syn_search_position_bias
-- Severity: error
-- Purpose:
--   验证合成搜索日志的位置衰减信号在 DWS 层真实存在：Rank 1 CTR > Rank 2 CTR > Rank 5 CTR。
-- =============================================================================

with pivoted as (
    select
        max(case when rank_position = 1 then position_ctr end) as ctr_r1,
        max(case when rank_position = 2 then position_ctr end) as ctr_r2,
        max(case when rank_position = 5 then position_ctr end) as ctr_r5
    from {{ ref('dws_syn_search_rank_ctr') }}
)

select *
from pivoted
where
    ctr_r1 is null
    or ctr_r2 is null
    or ctr_r5 is null
    or not (ctr_r1 > ctr_r2 and ctr_r2 > ctr_r5)
