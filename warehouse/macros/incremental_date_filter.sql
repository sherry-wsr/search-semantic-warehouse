{#
  Macro: incremental_date_filter(date_col)
  Purpose:
    统一封装离线数仓按日期分区增量加载与历史回溯补数（Backfill）过滤逻辑，
    配合 materialized='incremental' + incremental_strategy='delete+insert' + unique_key='<date_col>'
    实现等价于 Hive/Spark `INSERT OVERWRITE PARTITION` 的幂等分区覆盖。

  Modes:
    1. 显式回溯/切片模式：传入 --vars '{"start_date": "2018-05-01", "end_date": "2018-05-31"}'
       仅重算指定日期区间，支持任意历史补数或分段冷启动。
    2. 常规增量模式（is_incremental() 且未传 start_date/end_date）：
       自动从目标表当前最大日期回看 lookback_days（默认 3 天），兜底迟到或延迟更新的数据。
    3. 全量刷新模式（--full-refresh 或首次建表且未传日期区间）：
       不加过滤条件，加载全量历史分区。
#}
{% macro incremental_date_filter(date_col, target_date_col=none, extra_start_lookback_days=0) -%}
    {%- set start_date = var('start_date', none) -%}
    {%- set end_date = var('end_date', none) -%}
    {%- set lookback_days = var('lookback_days', 3) | int -%}
    {%- set tgt_col = target_date_col if target_date_col is not none else date_col -%}

    {%- if start_date is not none or end_date is not none -%}
        where 1 = 1
        {%- if start_date is not none %}
          {%- if extra_start_lookback_days | int > 0 %}
          and {{ date_col }} >= cast('{{ start_date }}' as date) - interval '{{ extra_start_lookback_days | int }}' day
          {%- else %}
          and {{ date_col }} >= cast('{{ start_date }}' as date)
          {%- endif %}
        {%- endif %}
        {%- if end_date is not none %}
          and {{ date_col }} <= cast('{{ end_date }}' as date)
        {%- endif %}
    {%- elif is_incremental() -%}
        where {{ date_col }} >= (
            select coalesce(max({{ tgt_col }}), date '1900-01-01') - interval '{{ lookback_days }}' day
            from {{ this }}
        )
    {%- endif -%}
{%- endmacro %}
