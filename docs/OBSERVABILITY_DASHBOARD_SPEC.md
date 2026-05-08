# Snowflake Observability Dashboard — Design Spec

**Author:** Architect Agent  
**Date:** 2026-02-22  
**Status:** Ready for implementation  

---

## Table of Contents

1. [Overview](#1-overview)
2. [Data Sources: What's Free vs What We Build](#2-data-sources)
3. [Pipeline Run Logging — Design Decision](#3-pipeline-run-logging)
4. [Schema Design (DDL)](#4-schema-design)
5. [Dashboard Sections](#5-dashboard-sections)
6. [Cortex AI Anomaly Detection](#6-cortex-ai-anomaly-detection)
7. [Implementation Plan](#7-implementation-plan)

---

## 1. Overview

A single Streamlit-in-Snowflake (SiS) app that gives a Snowflake admin a unified view of account health, pipeline status, and anomalies. Runs on `COMPUTE_WH`, reads from `ACCOUNT_USAGE` views (free, 2h latency) and custom pipeline log tables (real-time).

**App location:** `data-platform/dashboard/observability_app.py`  
**Database:** `DEV` (with cross-database reads for TEST/PROD freshness)  
**Schema for custom tables:** `DEV.OBSERVABILITY`  
**Warehouse:** `COMPUTE_WH`  

---

## 2. Data Sources

### What's Already Available (ACCOUNT_USAGE — no custom tables needed)

| Dashboard Section | ACCOUNT_USAGE View | Key Columns | Latency | Notes |
|---|---|---|---|---|
| **User & Role Activity** | `SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY` | `USER_NAME`, `CLIENT_IP`, `REPORTED_CLIENT_TYPE`, `IS_SUCCESS`, `EVENT_TIMESTAMP` | 2h | Failed logins, login frequency |
| | `SNOWFLAKE.ACCOUNT_USAGE.SESSIONS` | `USER_NAME`, `CREATED_ON`, `AUTHENTICATION_METHOD` | 2h | Active sessions |
| | `SNOWFLAKE.ACCOUNT_USAGE.USERS` | `NAME`, `LOGIN_NAME`, `LAST_SUCCESS_LOGIN`, `DISABLED`, `CREATED_ON` | 2h | Inactive user detection |
| | `SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_USERS` | `GRANTEE_NAME`, `ROLE`, `GRANTED_BY`, `CREATED_ON` | 2h | Role assignments |
| **Warehouse Health** | `SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY` | `WAREHOUSE_NAME`, `CREDITS_USED`, `START_TIME` | 2h | Credit burn rate |
| | `SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY` | `WAREHOUSE_NAME`, `QUEUED_OVERLOAD_TIME`, `EXECUTION_TIME`, `START_TIME` | 2h | Queue times, utilization |
| | `SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_LOAD_HISTORY` | `WAREHOUSE_NAME`, `AVG_RUNNING`, `AVG_QUEUED_LOAD` | 2h | Load patterns |
| **Query Performance** | `SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY` | `QUERY_ID`, `QUERY_TEXT`, `EXECUTION_STATUS`, `TOTAL_ELAPSED_TIME`, `BYTES_SCANNED`, `ROWS_PRODUCED`, `USER_NAME`, `WAREHOUSE_NAME`, `START_TIME`, `ERROR_MESSAGE` | 2h | Slow/failed queries, volume trends |
| **Security** | `SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY` | (see above) | 2h | Failed login patterns |
| | `SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY` | `USER_NAME`, `QUERY_ID`, `DIRECT_OBJECTS_ACCESSED`, `BASE_OBJECTS_ACCESSED` | 2h | Data access audit |
| | `SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES` | `GRANTEE_NAME`, `PRIVILEGE`, `GRANTED_ON`, `NAME`, `CREATED_ON` | 2h | Privilege change tracking |
| **Storage** | `SNOWFLAKE.ACCOUNT_USAGE.TABLE_STORAGE_METRICS` | `TABLE_CATALOG`, `TABLE_SCHEMA`, `TABLE_NAME`, `ACTIVE_BYTES`, `TIME_TRAVEL_BYTES`, `FAILSAFE_BYTES` | 2h | Per-table storage |
| | `SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY` | `DATABASE_NAME`, `AVERAGE_DATABASE_BYTES`, `USAGE_DATE` | 2h | Growth trends |
| **Data Freshness** | `<DB>.INFORMATION_SCHEMA.TABLES` | `TABLE_SCHEMA`, `TABLE_NAME`, `LAST_ALTERED`, `ROW_COUNT` | Real-time | Per-table last modified (already used in existing SiS app) |

### What We Need to Build (custom tables)

| Dashboard Section | Needs Custom Table | Why |
|---|---|---|
| **dbt Run Observability** | ✅ `DEV.OBSERVABILITY.DBT_RUN_RESULTS` | ACCOUNT_USAGE has no dbt-specific metadata (model names, test results, run status) |
| **dlt Run Observability** | ✅ `DEV.OBSERVABILITY.DLT_RUN_RESULTS` | ACCOUNT_USAGE has no dlt-specific metadata (pipeline name, row counts, load status) |
| **Cortex AI Anomaly Log** | ✅ `DEV.OBSERVABILITY.ANOMALY_LOG` | Store detected anomalies for history/trending |

---

## 3. Pipeline Run Logging — Design Decision

### Recommendation: Option B + A (hybrid)

**dbt → Option B: on-run-end hook** that writes run results directly to Snowflake.  
**dlt → Option A: post-load logging** where each pipeline script writes a log row after `pipeline.run()`.

### Why not the other options?

| Option | Verdict | Reason |
|---|---|---|
| **A (dlt log table)** | ✅ Use for dlt | dlt already returns `load_info` with row counts, status, duration. Just write it. |
| **B (dbt on-run-end hook)** | ✅ Use for dbt | Native dbt mechanism. `results` context var gives model-level timing, status, test results. No external wrapper needed. |
| **C (Python wrapper)** | ❌ Skip | Adds a layer of indirection. Both tools already expose their results natively — wrapping them gains nothing and adds a failure point. |
| **D (Parse artifacts)** | ❌ Skip | Fragile (file path assumptions), delayed (needs a separate parse step), and B already gives us the same data in real-time. |

### Why this is the right call

1. **Reliability:** Each tool logs its own results using its own native mechanism. No external dependencies.
2. **Latency:** Immediate — logged at the end of each run, not parsed later.
3. **Complexity:** Minimal. ~20 lines of dbt macro + ~10 lines of Python per dlt pipeline.
4. **Integration:** Both write to `DEV.OBSERVABILITY.*` — the dashboard queries one schema.

---

## 4. Schema Design

### New Schema

```sql
CREATE SCHEMA IF NOT EXISTS DEV.OBSERVABILITY;
GRANT USAGE ON SCHEMA DEV.OBSERVABILITY TO ROLE ACCOUNTADMIN;
```

### Table: `DEV.OBSERVABILITY.DBT_RUN_RESULTS`

Populated by dbt `on-run-end` hook after every `dbt run` and `dbt test`.

```sql
CREATE TABLE IF NOT EXISTS DEV.OBSERVABILITY.DBT_RUN_RESULTS (
    run_id              VARCHAR(64)     NOT NULL,   -- dbt invocation_id
    run_started_at      TIMESTAMP_TZ    NOT NULL,
    run_completed_at    TIMESTAMP_TZ    NOT NULL,
    command             VARCHAR(32)     NOT NULL,   -- 'run', 'test', 'build'
    target_name         VARCHAR(32)     NOT NULL,   -- 'dev', 'test', 'prod'
    target_database     VARCHAR(64)     NOT NULL,
    success             BOOLEAN         NOT NULL,
    total_models        INTEGER,
    successful_models   INTEGER,
    errored_models      INTEGER,
    skipped_models      INTEGER,
    total_tests         INTEGER,
    passed_tests        INTEGER,
    failed_tests        INTEGER,
    warned_tests        INTEGER,
    errored_tests       INTEGER,
    execution_time_s    FLOAT,                      -- total wall clock seconds
    git_sha             VARCHAR(40),                -- optional, from env var
    triggered_by        VARCHAR(128),               -- 'cli', 'github-actions', 'cron'
    inserted_at         TIMESTAMP_TZ    DEFAULT CURRENT_TIMESTAMP()
);
```

### Table: `DEV.OBSERVABILITY.DBT_MODEL_RESULTS`

Per-model detail from the same hook — enables model-level timing analysis.

```sql
CREATE TABLE IF NOT EXISTS DEV.OBSERVABILITY.DBT_MODEL_RESULTS (
    run_id              VARCHAR(64)     NOT NULL,   -- FK to DBT_RUN_RESULTS.run_id
    node_id             VARCHAR(256)    NOT NULL,   -- e.g. 'model.data_platform.dim_countries'
    node_type           VARCHAR(32)     NOT NULL,   -- 'model', 'test', 'seed', 'snapshot'
    node_name           VARCHAR(128)    NOT NULL,   -- e.g. 'dim_countries'
    status              VARCHAR(32)     NOT NULL,   -- 'success', 'error', 'skipped'
    execution_time_s    FLOAT,
    rows_affected       INTEGER,
    error_message       TEXT,
    inserted_at         TIMESTAMP_TZ    DEFAULT CURRENT_TIMESTAMP()
);
```

### Table: `DEV.OBSERVABILITY.DLT_RUN_RESULTS`

Populated by each dlt pipeline script after `pipeline.run()`.

```sql
CREATE TABLE IF NOT EXISTS DEV.OBSERVABILITY.DLT_RUN_RESULTS (
    run_id              VARCHAR(64)     NOT NULL,   -- UUID generated per run
    pipeline_name       VARCHAR(128)    NOT NULL,   -- 'countries', 'worldbank'
    destination_database VARCHAR(64)    NOT NULL,   -- 'DEV'
    destination_schema  VARCHAR(64)     NOT NULL,   -- 'RAW'
    started_at          TIMESTAMP_TZ    NOT NULL,
    completed_at        TIMESTAMP_TZ    NOT NULL,
    success             BOOLEAN         NOT NULL,
    rows_loaded         INTEGER,                    -- total rows from normalize info
    tables_loaded       INTEGER,                    -- count of destination tables touched
    error_message       TEXT,
    triggered_by        VARCHAR(128),               -- 'cli', 'cron', 'github-actions'
    inserted_at         TIMESTAMP_TZ    DEFAULT CURRENT_TIMESTAMP()
);
```

### Table: `DEV.OBSERVABILITY.ANOMALY_LOG`

Written by the Cortex AI anomaly detection section of the dashboard (or a scheduled task).

```sql
CREATE TABLE IF NOT EXISTS DEV.OBSERVABILITY.ANOMALY_LOG (
    anomaly_id          VARCHAR(64)     NOT NULL,   -- UUID
    detected_at         TIMESTAMP_TZ    NOT NULL,
    category            VARCHAR(64)     NOT NULL,   -- 'credit_spike', 'query_failure_rate', 'login_anomaly', 'stale_data'
    severity            VARCHAR(16)     NOT NULL,   -- 'low', 'medium', 'high'
    summary             TEXT            NOT NULL,   -- human-readable description
    details             VARIANT,                    -- raw metrics/context as JSON
    acknowledged        BOOLEAN         DEFAULT FALSE,
    inserted_at         TIMESTAMP_TZ    DEFAULT CURRENT_TIMESTAMP()
);
```

---

## 5. Dashboard Sections

### Layout: Sidebar navigation with 9 pages

```
Sidebar:
  📊 Overview (landing page)
  👥 User & Role Activity
  🏭 Warehouse Health
  🔍 Query Performance
  🔒 Security
  ⏱️ Data Freshness
  🔧 dbt Runs
  📥 dlt Runs
  💾 Storage
  🤖 AI Anomalies
```

### 5.1 Overview (Landing Page)

**Purpose:** At-a-glance health summary — the page you check first.

**Components:**
- **KPI row** (4 metrics): Credits used (24h), Failed queries (24h), Active users (24h), Anomalies detected (24h)
- **Pipeline status cards** (2 cards): Last dbt run (status + time ago), Last dlt run (status + time ago) — green/red/yellow
- **Environment freshness matrix** (reuse existing from `sis_app.py`): DEV/TEST/PROD × RAW/STAGING/ANALYTICS
- **Sparkline charts** (3): Credits/day (7d), Query volume/hour (24h), Failed logins/day (7d)

**Queries:**
```sql
-- Credits last 24h
SELECT SUM(CREDITS_USED) FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP());

-- Failed queries last 24h
SELECT COUNT(*) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
  AND EXECUTION_STATUS = 'FAIL';

-- Active users last 24h
SELECT COUNT(DISTINCT USER_NAME) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP());

-- Last dbt run
SELECT * FROM DEV.OBSERVABILITY.DBT_RUN_RESULTS
ORDER BY RUN_COMPLETED_AT DESC LIMIT 1;

-- Last dlt run
SELECT * FROM DEV.OBSERVABILITY.DLT_RUN_RESULTS
ORDER BY COMPLETED_AT DESC LIMIT 1;
```

### 5.2 User & Role Activity

**Purpose:** Who's using the account, which roles, and who's inactive.

**Components:**
- **Active users table** — last 30 days: user, login count, last login, most-used role, client type
- **Inactive users alert** — users with no login in 30+ days (highlight in red)
- **Role distribution bar chart** — queries per role (last 7d)
- **Login timeline** — line chart of logins/day over last 30d

**Queries:**
```sql
-- Active users with stats
SELECT
    lh.USER_NAME,
    COUNT(*) AS login_count,
    MAX(lh.EVENT_TIMESTAMP) AS last_login,
    MODE(lh.REPORTED_CLIENT_TYPE) AS primary_client,
    DATEDIFF('day', MAX(lh.EVENT_TIMESTAMP), CURRENT_TIMESTAMP()) AS days_since_login
FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY lh
WHERE lh.EVENT_TIMESTAMP >= DATEADD('day', -30, CURRENT_TIMESTAMP())
  AND lh.IS_SUCCESS = 'YES'
GROUP BY lh.USER_NAME
ORDER BY last_login DESC;

-- Inactive users (no login in 30+ days)
SELECT NAME, LOGIN_NAME, LAST_SUCCESS_LOGIN, DISABLED,
       DATEDIFF('day', LAST_SUCCESS_LOGIN, CURRENT_TIMESTAMP()) AS days_inactive
FROM SNOWFLAKE.ACCOUNT_USAGE.USERS
WHERE LAST_SUCCESS_LOGIN < DATEADD('day', -30, CURRENT_TIMESTAMP())
   OR LAST_SUCCESS_LOGIN IS NULL
ORDER BY days_inactive DESC;

-- Queries by role (last 7d)
SELECT ROLE_NAME, COUNT(*) AS query_count
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
GROUP BY ROLE_NAME
ORDER BY query_count DESC;
```

### 5.3 Warehouse Health

**Purpose:** Are warehouses right-sized? Where are credits going?

**Components:**
- **Credit burn rate table** — per warehouse: credits/day (7d avg), credits MTD, trend sparkline
- **Queue time chart** — avg queued_overload_time per warehouse per hour (last 24h), bar chart
- **Utilization heatmap** — hour-of-day × day-of-week, colored by avg running queries (per warehouse selector)
- **Warehouse comparison** — stacked bar: COMPUTE_WH vs DBT_WH vs DLT_WH credit usage over last 30d

**Queries:**
```sql
-- Credit burn per warehouse (last 7 days, daily)
SELECT WAREHOUSE_NAME, DATE_TRUNC('day', START_TIME) AS day,
       SUM(CREDITS_USED) AS daily_credits
FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
GROUP BY WAREHOUSE_NAME, day
ORDER BY WAREHOUSE_NAME, day;

-- Queue times per warehouse (last 24h, hourly)
SELECT WAREHOUSE_NAME,
       DATE_TRUNC('hour', START_TIME) AS hour,
       AVG(QUEUED_OVERLOAD_TIME) / 1000 AS avg_queue_sec,
       COUNT(*) AS query_count
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
  AND WAREHOUSE_NAME IS NOT NULL
GROUP BY WAREHOUSE_NAME, hour
ORDER BY hour;

-- Utilization heatmap data
SELECT WAREHOUSE_NAME,
       DAYOFWEEK(START_TIME) AS dow,
       HOUR(START_TIME) AS hour_of_day,
       COUNT(*) AS query_count,
       AVG(TOTAL_ELAPSED_TIME) / 1000 AS avg_elapsed_sec
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
  AND WAREHOUSE_NAME IS NOT NULL
GROUP BY WAREHOUSE_NAME, dow, hour_of_day;
```

### 5.4 Query Performance

**Purpose:** Find slow queries, track failure rates, understand query volume.

**Components:**
- **Slow queries table** — top 20 queries by `TOTAL_ELAPSED_TIME` in last 24h, with user, warehouse, bytes scanned, truncated SQL
- **Failed queries table** — last 50 failed queries with error message, user, time
- **Query volume trend** — line chart: queries/hour over last 7d, colored by warehouse
- **Bytes scanned trend** — area chart: total bytes scanned/day over last 30d
- **Filters:** warehouse selector, time range selector (24h / 7d / 30d)

**Queries:**
```sql
-- Top 20 slowest queries (last 24h)
SELECT QUERY_ID, USER_NAME, WAREHOUSE_NAME, EXECUTION_STATUS,
       TOTAL_ELAPSED_TIME / 1000 AS elapsed_sec,
       BYTES_SCANNED, ROWS_PRODUCED,
       LEFT(QUERY_TEXT, 200) AS query_preview,
       START_TIME
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
  AND TOTAL_ELAPSED_TIME > 0
ORDER BY TOTAL_ELAPSED_TIME DESC
LIMIT 20;

-- Failed queries (last 7d)
SELECT QUERY_ID, USER_NAME, WAREHOUSE_NAME, ERROR_CODE, ERROR_MESSAGE,
       LEFT(QUERY_TEXT, 200) AS query_preview, START_TIME
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
  AND EXECUTION_STATUS = 'FAIL'
ORDER BY START_TIME DESC
LIMIT 50;

-- Query volume per hour (last 7d)
SELECT DATE_TRUNC('hour', START_TIME) AS hour,
       WAREHOUSE_NAME,
       COUNT(*) AS query_count
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
GROUP BY hour, WAREHOUSE_NAME
ORDER BY hour;
```

### 5.5 Security

**Purpose:** Failed logins, unusual access, privilege changes.

**Components:**
- **Failed login timeline** — bar chart: failed logins/day (last 30d)
- **Failed login detail table** — last 100 failed logins: user, IP, client type, timestamp
- **Top IPs** — table of IPs with most failed logins (potential brute force)
- **Recent privilege changes** — grants created/revoked in last 7d
- **Anomaly callout** — if >5 failed logins from same IP in 1 hour, show red alert banner

**Queries:**
```sql
-- Failed logins (last 30d, daily)
SELECT DATE_TRUNC('day', EVENT_TIMESTAMP) AS day,
       COUNT(*) AS failed_count
FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
WHERE IS_SUCCESS = 'NO'
  AND EVENT_TIMESTAMP >= DATEADD('day', -30, CURRENT_TIMESTAMP())
GROUP BY day ORDER BY day;

-- Failed login detail
SELECT USER_NAME, CLIENT_IP, REPORTED_CLIENT_TYPE, ERROR_CODE, ERROR_MESSAGE,
       EVENT_TIMESTAMP
FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
WHERE IS_SUCCESS = 'NO'
  AND EVENT_TIMESTAMP >= DATEADD('day', -7, CURRENT_TIMESTAMP())
ORDER BY EVENT_TIMESTAMP DESC
LIMIT 100;

-- Suspicious IPs (>5 failures in any 1h window)
SELECT CLIENT_IP, COUNT(*) AS fail_count,
       MIN(EVENT_TIMESTAMP) AS first_attempt,
       MAX(EVENT_TIMESTAMP) AS last_attempt
FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
WHERE IS_SUCCESS = 'NO'
  AND EVENT_TIMESTAMP >= DATEADD('day', -7, CURRENT_TIMESTAMP())
GROUP BY CLIENT_IP
HAVING COUNT(*) >= 5
ORDER BY fail_count DESC;

-- Recent privilege changes
SELECT CREATED_ON, PRIVILEGE, GRANTED_ON, NAME AS object_name,
       GRANTEE_NAME, GRANTED_BY
FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
WHERE CREATED_ON >= DATEADD('day', -7, CURRENT_TIMESTAMP())
ORDER BY CREATED_ON DESC
LIMIT 50;
```

### 5.6 Data Freshness

**Purpose:** Is each table up-to-date? Detect stale data.

**Components:**
- **Freshness matrix** — DEV/TEST/PROD × RAW/STAGING/ANALYTICS (reuse existing logic from `sis_app.py`)
- **Per-table freshness** — table: schema, table name, last_altered, row_count, staleness indicator (🟢 <24h, 🟡 <7d, 🔴 >7d)
- **Stale data alerts** — list tables where LAST_ALTERED > 7 days (configurable threshold)
- **Environment selector** — dropdown to switch DEV/TEST/PROD

**Queries:**
```sql
-- Per-table freshness for selected database
SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, ROW_COUNT, LAST_ALTERED,
       DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) AS hours_since_update,
       CASE
           WHEN DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) < 24 THEN 'fresh'
           WHEN DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) < 168 THEN 'aging'
           ELSE 'stale'
       END AS freshness_status
FROM {db}.INFORMATION_SCHEMA.TABLES
WHERE TABLE_SCHEMA IN ('RAW', 'STAGING', 'ANALYTICS')
ORDER BY TABLE_SCHEMA, TABLE_NAME;
```

### 5.7 dbt Run Observability

**Purpose:** Did dbt succeed? Which models are slow? Are tests passing?

**Data source:** `DEV.OBSERVABILITY.DBT_RUN_RESULTS` + `DEV.OBSERVABILITY.DBT_MODEL_RESULTS`

**Components:**
- **Last run status card** — big green/red indicator, time ago, run duration, target
- **Run history table** — last 30 runs: status, duration, models passed/failed, tests passed/failed, target, triggered_by
- **Run success rate** — donut chart: success vs failure over last 30d
- **Slowest models chart** — horizontal bar: top 10 models by avg execution_time_s (last 10 runs)
- **Test results** — table of recently failed/warned tests with error messages
- **Model execution timeline** — line chart: per-model execution time over last 10 runs (select model from dropdown)

**Queries:**
```sql
-- Run history
SELECT * FROM DEV.OBSERVABILITY.DBT_RUN_RESULTS
ORDER BY RUN_COMPLETED_AT DESC LIMIT 30;

-- Slowest models (avg over last 10 runs)
SELECT m.NODE_NAME, m.NODE_TYPE,
       AVG(m.EXECUTION_TIME_S) AS avg_time_s,
       COUNT(*) AS run_count
FROM DEV.OBSERVABILITY.DBT_MODEL_RESULTS m
JOIN (SELECT RUN_ID FROM DEV.OBSERVABILITY.DBT_RUN_RESULTS
      WHERE COMMAND = 'run' ORDER BY RUN_COMPLETED_AT DESC LIMIT 10) r
  ON m.RUN_ID = r.RUN_ID
WHERE m.NODE_TYPE = 'model'
GROUP BY m.NODE_NAME, m.NODE_TYPE
ORDER BY avg_time_s DESC
LIMIT 10;

-- Failed tests (last 7 days)
SELECT m.RUN_ID, m.NODE_NAME, m.STATUS, m.ERROR_MESSAGE, m.INSERTED_AT
FROM DEV.OBSERVABILITY.DBT_MODEL_RESULTS m
WHERE m.NODE_TYPE = 'test' AND m.STATUS IN ('fail', 'error')
  AND m.INSERTED_AT >= DATEADD('day', -7, CURRENT_TIMESTAMP())
ORDER BY m.INSERTED_AT DESC;
```

### 5.8 dlt Run Observability

**Purpose:** Did ingestion succeed? How many rows loaded?

**Data source:** `DEV.OBSERVABILITY.DLT_RUN_RESULTS`

**Components:**
- **Last run per pipeline** — status cards for `countries` and `worldbank` pipelines
- **Run history table** — last 30 runs: pipeline, status, rows loaded, duration, triggered_by
- **Row count trend** — line chart: rows loaded per run over time, per pipeline
- **Error log** — failed runs with error messages

**Queries:**
```sql
-- Last run per pipeline
SELECT * FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY PIPELINE_NAME ORDER BY COMPLETED_AT DESC) AS rn
    FROM DEV.OBSERVABILITY.DLT_RUN_RESULTS
) WHERE rn = 1;

-- Run history
SELECT * FROM DEV.OBSERVABILITY.DLT_RUN_RESULTS
ORDER BY COMPLETED_AT DESC LIMIT 30;

-- Errors
SELECT * FROM DEV.OBSERVABILITY.DLT_RUN_RESULTS
WHERE SUCCESS = FALSE
ORDER BY COMPLETED_AT DESC LIMIT 20;
```

### 5.9 Storage

**Purpose:** Where is storage going? Is it growing unexpectedly?

**Components:**
- **Database storage summary** — table: database, active bytes, time travel, failsafe, total (formatted as GB)
- **Growth trend** — line chart: total storage per database over last 90d
- **Top tables by size** — bar chart: top 20 tables by active_bytes
- **Time travel + failsafe breakdown** — stacked bar per database

**Queries:**
```sql
-- Per-database storage (latest)
SELECT DATABASE_NAME,
       AVERAGE_DATABASE_BYTES / POWER(1024, 3) AS active_gb,
       AVERAGE_FAILSAFE_BYTES / POWER(1024, 3) AS failsafe_gb
FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY
WHERE USAGE_DATE = (SELECT MAX(USAGE_DATE) FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY)
ORDER BY active_gb DESC;

-- Growth trend (last 90d)
SELECT USAGE_DATE, DATABASE_NAME,
       AVERAGE_DATABASE_BYTES / POWER(1024, 3) AS active_gb
FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY
WHERE USAGE_DATE >= DATEADD('day', -90, CURRENT_DATE())
ORDER BY USAGE_DATE;

-- Top tables by size
SELECT TABLE_CATALOG, TABLE_SCHEMA, TABLE_NAME,
       ACTIVE_BYTES / POWER(1024, 2) AS active_mb,
       TIME_TRAVEL_BYTES / POWER(1024, 2) AS time_travel_mb,
       FAILSAFE_BYTES / POWER(1024, 2) AS failsafe_mb
FROM SNOWFLAKE.ACCOUNT_USAGE.TABLE_STORAGE_METRICS
WHERE ACTIVE_BYTES > 0
ORDER BY ACTIVE_BYTES DESC
LIMIT 20;
```

---

## 6. Cortex AI Anomaly Detection

**Approach:** On each dashboard load (or on a scheduled cadence via cron), gather key metrics from the last 24h and pass them to Cortex `COMPLETE()` with `llama3.1-70b` to flag anomalies.

### What to feed the model

Gather these metrics into a JSON summary:

```sql
-- Build a metrics snapshot for Cortex
WITH credit_stats AS (
    SELECT WAREHOUSE_NAME, SUM(CREDITS_USED) AS credits_24h
    FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
    WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
    GROUP BY WAREHOUSE_NAME
),
credit_baseline AS (
    SELECT WAREHOUSE_NAME,
           AVG(daily_credits) AS avg_daily_credits,
           STDDEV(daily_credits) AS stddev_daily_credits
    FROM (
        SELECT WAREHOUSE_NAME, DATE_TRUNC('day', START_TIME) AS day,
               SUM(CREDITS_USED) AS daily_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
          AND START_TIME < DATEADD('hour', -24, CURRENT_TIMESTAMP())
        GROUP BY WAREHOUSE_NAME, day
    )
    GROUP BY WAREHOUSE_NAME
),
failed_queries AS (
    SELECT COUNT(*) AS fail_count_24h,
           (SELECT COUNT(*) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())) AS total_count_24h
    FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
    WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
      AND EXECUTION_STATUS = 'FAIL'
),
failed_logins AS (
    SELECT COUNT(*) AS failed_login_count_24h
    FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
    WHERE IS_SUCCESS = 'NO'
      AND EVENT_TIMESTAMP >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
)
SELECT OBJECT_CONSTRUCT(
    'credit_usage', (SELECT ARRAY_AGG(OBJECT_CONSTRUCT('warehouse', cs.WAREHOUSE_NAME, 'credits_24h', cs.credits_24h, 'avg_30d', cb.avg_daily_credits, 'stddev_30d', cb.stddev_daily_credits)) FROM credit_stats cs LEFT JOIN credit_baseline cb ON cs.WAREHOUSE_NAME = cb.WAREHOUSE_NAME),
    'failed_queries', (SELECT OBJECT_CONSTRUCT('count_24h', fail_count_24h, 'total_24h', total_count_24h, 'failure_rate', DIV0(fail_count_24h, total_count_24h)) FROM failed_queries),
    'failed_logins', (SELECT failed_login_count_24h FROM failed_logins)
) AS metrics_snapshot;
```

### Cortex call

```sql
SELECT SNOWFLAKE.CORTEX.COMPLETE(
    'llama3.1-70b',
    CONCAT(
        'You are a Snowflake observability analyst. Analyze these metrics and report any anomalies. ',
        'For each anomaly, provide: category, severity (low/medium/high), and a one-sentence summary. ',
        'If nothing is anomalous, say "No anomalies detected." ',
        'Metrics: ', :metrics_json
    )
) AS analysis;
```

### Logging detected anomalies

Parse the Cortex response in Python (Streamlit) and insert rows into `DEV.OBSERVABILITY.ANOMALY_LOG`. The dashboard displays:

- **Active anomalies** — unacknowledged anomalies from last 7d
- **Anomaly timeline** — chart of anomaly count by day/severity over last 30d
- **Acknowledge button** — mark anomalies as reviewed (sets `acknowledged = TRUE`)

### Anomaly categories to detect

| Category | Signal | Threshold |
|---|---|---|
| `credit_spike` | credits_24h > avg_30d + 2×stddev | Statistical outlier |
| `query_failure_rate` | failure_rate > 5% in 24h | Baseline comparison |
| `login_anomaly` | >10 failed logins in 24h | Absolute threshold |
| `stale_data` | RAW tables not updated in >48h | Expected cadence |
| `slow_query_spike` | >5 queries exceeding 5min in 24h | Count threshold |
| `warehouse_queue` | avg queue time > 30s in any hour | Latency threshold |

**Note:** The Cortex LLM provides natural-language reasoning on top of these signals. We pass the raw numbers + baselines and let it determine what's worth flagging. The categories above are for structured logging of its output.

---

## 7. Implementation Plan

### Phase 1: Schema & Tables (Snowflake Agent)

**Tasks:**
1. Create `DEV.OBSERVABILITY` schema
2. Create all 4 tables (DDL from Section 4)
3. Grant appropriate permissions
4. Verify `SNOWFLAKE.ACCOUNT_USAGE` access works from ACCOUNTADMIN

**Estimated effort:** 15 min

```sql
-- Complete setup script
USE ROLE ACCOUNTADMIN;
USE DATABASE DEV;

CREATE SCHEMA IF NOT EXISTS OBSERVABILITY;

-- [paste all 4 CREATE TABLE statements from Section 4]

-- Verify ACCOUNT_USAGE access
SELECT COUNT(*) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
WHERE START_TIME >= DATEADD('hour', -1, CURRENT_TIMESTAMP());
```

### Phase 2: dlt Logging (Python Agent)

**Tasks:**
1. Add a `log_dlt_run()` helper function (shared module or inline in each pipeline)
2. Modify `countries_pipeline.py` and `worldbank_pipeline.py` to call it after `pipeline.run()`
3. Test: run both pipelines and verify rows appear in `DEV.OBSERVABILITY.DLT_RUN_RESULTS`

**Implementation sketch:**

```python
# ingestion/observability.py
import uuid
from datetime import datetime, timezone
import snowflake.connector

def log_dlt_run(pipeline_name: str, load_info, started_at: datetime,
                database: str = "DEV", schema: str = "RAW",
                triggered_by: str = "cli"):
    completed_at = datetime.now(timezone.utc)
    success = load_info.has_failed_jobs == False  # noqa
    row_counts = pipeline.last_trace.last_normalize_info.row_counts
    total_rows = sum(v for k, v in row_counts.items() if not k.startswith("_dlt"))

    # Connect and insert (reuse dlt's Snowflake creds)
    conn = snowflake.connector.connect(...)  # use same creds from secrets.toml
    conn.cursor().execute("""
        INSERT INTO DEV.OBSERVABILITY.DLT_RUN_RESULTS
        (run_id, pipeline_name, destination_database, destination_schema,
         started_at, completed_at, success, rows_loaded, tables_loaded,
         error_message, triggered_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (str(uuid.uuid4()), pipeline_name, database, schema,
          started_at.isoformat(), completed_at.isoformat(), success,
          total_rows, len(row_counts), None if success else str(load_info), triggered_by))
    conn.close()
```

### Phase 3: dbt Logging (dbt Agent)

**Tasks:**
1. Create `macros/log_run_results.sql` — an `on-run-end` macro
2. Add `on-run-end: ["{{ log_run_results() }}"]` to `dbt_project.yml`
3. Test: run `dbt run` and `dbt test`, verify rows in both observability tables

**Implementation sketch:**

```sql
-- macros/log_run_results.sql
{% macro log_run_results() %}
  {% if execute %}
    {% set run_id = invocation_id %}
    {% set run_started = run_started_at.isoformat() %}
    {% set cmd = flags.WHICH %}
    {% set target_name = target.name %}
    {% set target_db = target.database %}

    {# Count results by status #}
    {% set ns = namespace(
        models_ok=0, models_err=0, models_skip=0,
        tests_ok=0, tests_fail=0, tests_warn=0, tests_err=0,
        total_time=0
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

    {# Insert run summary #}
    {% set insert_sql %}
      INSERT INTO DEV.OBSERVABILITY.DBT_RUN_RESULTS
      (run_id, run_started_at, run_completed_at, command, target_name, target_database,
       success, total_models, successful_models, errored_models, skipped_models,
       total_tests, passed_tests, failed_tests, warned_tests, errored_tests,
       execution_time_s, triggered_by)
      VALUES (
        '{{ run_id }}',
        '{{ run_started }}',
        CURRENT_TIMESTAMP(),
        '{{ cmd }}',
        '{{ target_name }}',
        '{{ target_db }}',
        {{ success }},
        {{ ns.models_ok + ns.models_err + ns.models_skip }},
        {{ ns.models_ok }}, {{ ns.models_err }}, {{ ns.models_skip }},
        {{ ns.tests_ok + ns.tests_fail + ns.tests_warn + ns.tests_err }},
        {{ ns.tests_ok }}, {{ ns.tests_fail }}, {{ ns.tests_warn }}, {{ ns.tests_err }},
        {{ ns.total_time }},
        '{{ env_var("DBT_TRIGGERED_BY", "cli") }}'
      )
    {% endset %}
    {% do run_query(insert_sql) %}

    {# Insert per-node detail #}
    {% for res in results %}
      {% set detail_sql %}
        INSERT INTO DEV.OBSERVABILITY.DBT_MODEL_RESULTS
        (run_id, node_id, node_type, node_name, status, execution_time_s,
         rows_affected, error_message)
        VALUES (
          '{{ run_id }}',
          '{{ res.node.unique_id }}',
          '{{ res.node.resource_type }}',
          '{{ res.node.name }}',
          '{{ res.status }}',
          {{ res.execution_time }},
          {{ res.adapter_response.rows_affected if res.adapter_response.rows_affected else 'NULL' }},
          {{ "'" ~ res.message | replace("'", "''") ~ "'" if res.status in ['error', 'fail'] else 'NULL' }}
        )
      {% endset %}
      {% do run_query(detail_sql) %}
    {% endfor %}

    {{ log("Observability: logged " ~ results | length ~ " results to DEV.OBSERVABILITY", info=True) }}
  {% endif %}
{% endmacro %}
```

### Phase 4: Streamlit Dashboard (Python Agent)

**Tasks:**
1. Create `data-platform/dashboard/observability_app.py`
2. Implement all 9 pages using Snowpark session (same pattern as existing `sis_app.py`)
3. Use `st.navigation` or sidebar radio for page routing
4. All queries use `session.sql()` — no external connectors
5. Cache with `@st.cache_data(ttl=300)` for ACCOUNT_USAGE queries (data is already 2h stale, 5min cache is fine)
6. Cortex call via `session.sql("SELECT SNOWFLAKE.CORTEX.COMPLETE(...)")`

**Tech notes:**
- Charts: Plotly (`px.bar`, `px.line`, `px.scatter`, `px.pie`, `px.imshow` for heatmap)
- Status indicators: `st.metric`, `st.success`/`st.error`/`st.warning` for pipeline status
- Use `st.tabs` within pages where it makes sense (e.g., Query Performance: Slow | Failed | Volume)
- Anomaly acknowledge: `st.button` → `session.sql("UPDATE DEV.OBSERVABILITY.ANOMALY_LOG SET acknowledged = TRUE WHERE anomaly_id = ...")`

### Phase 5: Integration & Polish

**Tasks:**
1. Add `environment.yml` entry for the SiS app (if deploying to Snowflake)
2. Update `data-platform/README.md` with observability section
3. Set `triggered_by` env var in GitHub Actions workflows (`DBT_TRIGGERED_BY=github-actions`)
4. Optional: Add a cron job to run Cortex anomaly detection every 6h (instead of on-dashboard-load only)

---

## Implementation Order

```
Phase 1 → Snowflake Agent  (schema + tables)
    ↓
Phase 2 → Python Agent     (dlt logging)
Phase 3 → dbt Agent        (dbt on-run-end hook)   ← can run in parallel with Phase 2
    ↓
Phase 4 → Python Agent     (Streamlit dashboard)    ← needs Phase 1-3 done
    ↓
Phase 5 → All agents       (integration, polish)
```

**Total estimated effort:** ~4-6 hours of agent work across all phases.

---

## Risk: ACCOUNT_USAGE 2-Hour Latency

The biggest gotcha: `SNOWFLAKE.ACCOUNT_USAGE` views have **up to 2 hours of latency**. This means:

- The dashboard won't show the very latest queries/logins/credit usage
- Pipeline run logs (`DEV.OBSERVABILITY.*`) are real-time — these will always be more current
- The Overview page should display a "Data as of ~2h ago" disclaimer for ACCOUNT_USAGE sections
- For real-time query monitoring, we could later add `SNOWFLAKE.INFORMATION_SCHEMA.QUERY_HISTORY` (real-time but limited to last 7 days and current warehouse) — but ACCOUNT_USAGE is better for the dashboard use case

This is acceptable for an admin dashboard that's checked periodically, not a real-time alerting system.
