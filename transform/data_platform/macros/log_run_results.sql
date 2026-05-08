{% macro log_run_results() %}
  {#
    on-run-end hook: logs dbt run/test results to DEV.OBSERVABILITY.
    Writes one row to DBT_RUN_RESULTS (run summary) and one row per
    model/test node to DBT_MODEL_RESULTS.
    Set DBT_TRIGGERED_BY env var to 'github-actions' or 'cron' when not running locally.
  #}
  {% if execute %}
    {% set run_id = invocation_id %}
    {% set run_started = run_started_at.isoformat() %}
    {% set cmd = flags.WHICH %}

    {% set ns = namespace(
        models_ok=0, models_err=0, models_skip=0,
        tests_ok=0, tests_fail=0, tests_warn=0, tests_err=0,
        total_time=0.0
    ) %}

    {% for res in results %}
      {% if res.node.resource_type == 'model' %}
        {% if res.status == 'success' %}{% set ns.models_ok = ns.models_ok + 1 %}
        {% elif res.status == 'error' %}{% set ns.models_err = ns.models_err + 1 %}
        {% else %}{% set ns.models_skip = ns.models_skip + 1 %}{% endif %}
      {% elif res.node.resource_type == 'test' %}
        {% if res.status == 'pass' %}{% set ns.tests_ok = ns.tests_ok + 1 %}
        {% elif res.status == 'fail' %}{% set ns.tests_fail = ns.tests_fail + 1 %}
        {% elif res.status == 'warn' %}{% set ns.tests_warn = ns.tests_warn + 1 %}
        {% else %}{% set ns.tests_err = ns.tests_err + 1 %}{% endif %}
      {% endif %}
      {% set ns.total_time = ns.total_time + res.execution_time %}
    {% endfor %}

    {% set success = (ns.models_err == 0 and ns.tests_fail == 0 and ns.tests_err == 0) %}

    {# Insert run-level summary #}
    {% set insert_run_sql %}
      INSERT INTO DEV.OBSERVABILITY.DBT_RUN_RESULTS
        (run_id, run_started_at, run_completed_at, command, target_name, target_database,
         success, total_models, successful_models, errored_models, skipped_models,
         total_tests, passed_tests, failed_tests, warned_tests, errored_tests,
         execution_time_s, triggered_by)
      VALUES (
        '{{ run_id }}',
        '{{ run_started }}'::TIMESTAMP_TZ,
        CURRENT_TIMESTAMP(),
        '{{ cmd }}',
        '{{ target.name }}',
        '{{ target.database }}',
        {{ success }},
        {{ ns.models_ok + ns.models_err + ns.models_skip }},
        {{ ns.models_ok }}, {{ ns.models_err }}, {{ ns.models_skip }},
        {{ ns.tests_ok + ns.tests_fail + ns.tests_warn + ns.tests_err }},
        {{ ns.tests_ok }}, {{ ns.tests_fail }}, {{ ns.tests_warn }}, {{ ns.tests_err }},
        {{ ns.total_time }},
        '{{ env_var("DBT_TRIGGERED_BY", "cli") }}'
      )
    {% endset %}
    {% do run_query(insert_run_sql) %}

    {# Insert per-node detail #}
    {% for res in results %}
      {% set err_msg = '' %}
      {% if res.status in ['error', 'fail'] and res.message %}
        {% set err_msg = res.message | replace("'", "''") | truncate(500, end='...') %}
      {% endif %}
      {% set insert_node_sql %}
        INSERT INTO DEV.OBSERVABILITY.DBT_MODEL_RESULTS
          (run_id, node_id, node_type, node_name, status, execution_time_s, error_message)
        VALUES (
          '{{ run_id }}',
          '{{ res.node.unique_id | replace("'", "''") }}',
          '{{ res.node.resource_type }}',
          '{{ res.node.name }}',
          '{{ res.status }}',
          {{ res.execution_time }},
          {{ "'" ~ err_msg ~ "'" if err_msg else 'NULL' }}
        )
      {% endset %}
      {% do run_query(insert_node_sql) %}
    {% endfor %}

    {{ log("[observability] Logged " ~ results | length ~ " results for run_id=" ~ run_id, info=True) }}
  {% endif %}
{% endmacro %}
