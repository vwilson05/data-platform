{% macro show_columns(table) %}
{% set query %}
    select column_name, data_type
    from DEV.INFORMATION_SCHEMA.COLUMNS
    where table_schema = 'RAW'
      and table_name = upper('{{ table }}')
    order by ordinal_position
{% endset %}
{% set results = run_query(query) %}
{% if execute %}
    {% for row in results %}
        {{ log(row[0] ~ " | " ~ row[1], info=True) }}
    {% endfor %}
{% endif %}
{% endmacro %}
