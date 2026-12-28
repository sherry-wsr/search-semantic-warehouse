{#
  Override dbt's default schema naming so custom schemas render cleanly as
  `stg`, `dwd`, `dim`, `dws`, `ads`, `snapshots` instead of `main_dwd`, `main_dim`, etc.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- set default_schema = target.schema -%}
    {%- if custom_schema_name is none -%}
        {{ default_schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
