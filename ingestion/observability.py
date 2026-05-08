"""Observability logging for dlt pipeline runs → DEV.OBSERVABILITY.DLT_RUN_RESULTS

Note: Observability data always writes to DEV.OBSERVABILITY — it is a central
log store, not per-environment. The destination_database param records WHERE
the pipeline loaded data (DEV/TEST/PROD), not where the log row is written.
"""

import uuid
import os
from datetime import datetime, timezone

import snowflake.connector

# Observability schema lives in DEV — central log store, not per-environment
_OBSERVABILITY_DB = "DEV"


def _get_conn():
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        password=os.environ["SNOWFLAKE_PASSWORD"],
        role="ACCOUNTADMIN",
        warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH"),
        database=_OBSERVABILITY_DB,
    )


def log_dlt_run(
    pipeline_name: str,
    load_info,
    started_at: datetime,
    destination_database: str = "DEV",
    destination_schema: str = "RAW",
    triggered_by: str = "cli",
) -> None:
    """Write a run log row to DEV.OBSERVABILITY.DLT_RUN_RESULTS after a dlt pipeline.run()."""
    completed_at = datetime.now(timezone.utc)
    success = not load_info.has_failed_jobs

    row_counts = {}
    try:
        norm_info = load_info.pipeline.last_trace.last_normalize_info
        if hasattr(norm_info, "row_counts"):
            row_counts = {k: v for k, v in norm_info.row_counts.items() if not k.startswith("_dlt")}
    except Exception:
        pass

    total_rows = sum(row_counts.values()) if row_counts else 0
    tables_loaded = len(row_counts)
    error_message = None if success else str(load_info)

    conn = _get_conn()
    try:
        conn.cursor().execute(
            """
            INSERT INTO DEV.OBSERVABILITY.DLT_RUN_RESULTS
              (run_id, pipeline_name, destination_database, destination_schema,
               started_at, completed_at, success, rows_loaded, tables_loaded,
               error_message, triggered_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                pipeline_name,
                destination_database,
                destination_schema,
                started_at.isoformat(),
                completed_at.isoformat(),
                success,
                total_rows,
                tables_loaded,
                error_message,
                triggered_by,
            ),
        )
        print(f"[observability] Logged {pipeline_name} run: success={success}, rows={total_rows}")
    finally:
        conn.close()
