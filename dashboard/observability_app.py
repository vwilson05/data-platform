# Streamlit in Snowflake (SiS) — Observability Dashboard
"""
Snowflake Observability Dashboard
----------------------------------
9-page admin dashboard: overview, user activity, warehouse health,
query performance, security, data freshness, dbt/dlt runs, storage,
and Cortex AI anomaly detection.

Uses ACCOUNT_USAGE views (up to 2h latency) + DEV.OBSERVABILITY custom tables.
"""

import json
import uuid
from datetime import datetime, timezone

import streamlit as st
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd
from snowflake.snowpark.context import get_active_session

session = get_active_session()
current_db = session.sql("SELECT CURRENT_DATABASE()").collect()[0][0]

st.set_page_config(page_title="Observability Dashboard", layout="wide")

NO_DATA = "⏳ No data available yet — ACCOUNT_USAGE views populate within 2 hours of activity."
LATENCY_NOTE = "ℹ️ Data as of ~2h ago (ACCOUNT_USAGE latency)"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _q(sql: str) -> pd.DataFrame:
    """Run SQL and return lowercase-column DataFrame."""
    df = session.sql(sql).to_pandas()
    df.columns = df.columns.str.lower()
    return df


def _safe_q(sql: str) -> pd.DataFrame:
    """Query with exception handling — returns empty DataFrame on error."""
    try:
        return _q(sql)
    except Exception:
        return pd.DataFrame()


def _esc(s) -> str:
    """Escape a value for safe interpolation into a Snowflake SQL string literal.

    Snowpark does not support the DB-API 'params' keyword argument in session.sql().
    Use this helper with f-string interpolation instead.
    """
    return str(s).replace("'", "''")


def _time_ago(ts) -> str:
    if ts is None or pd.isna(ts):
        return "—"
    if isinstance(ts, str):
        ts = pd.Timestamp(ts)
    now = pd.Timestamp.now(tz="UTC")
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    delta = now - ts
    hours = delta.total_seconds() / 3600
    if hours < 1:
        return f"{int(delta.total_seconds() / 60)}m ago"
    if hours < 24:
        return f"{int(hours)}h ago"
    return f"{int(hours / 24)}d ago"


def _freshness_icon(ts) -> str:
    if ts is None or pd.isna(ts):
        return "🔴"
    if isinstance(ts, str):
        ts = pd.Timestamp(ts)
    now = pd.Timestamp.now(tz="UTC")
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    hours = (now - ts).total_seconds() / 3600
    if hours < 24:
        return "🟢"
    if hours < 168:
        return "🟡"
    return "🔴"


# ---------------------------------------------------------------------------
# Sidebar navigation
# ---------------------------------------------------------------------------

page = st.sidebar.radio("Navigation", [
    "📊 Overview",
    "👥 User & Role Activity",
    "🏭 Warehouse Health",
    "🔍 Query Performance",
    "🔒 Security",
    "⏱️ Data Freshness",
    "🔧 dbt Runs",
    "📥 dlt Runs",
    "💾 Storage",
    "🤖 AI Anomalies",
])


# ===================================================================
# PAGE: Overview
# ===================================================================
if page == "📊 Overview":
    st.title("📊 Observability Overview")
    st.caption(f"{current_db} environment · {LATENCY_NOTE}")

    # KPI row
    @st.cache_data(ttl=300)
    def _overview_kpis():
        credits = _safe_q("""
            SELECT COALESCE(SUM(CREDITS_USED), 0) AS val
            FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
        """)
        failed_q = _safe_q("""
            SELECT COUNT(*) AS val FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
              AND EXECUTION_STATUS = 'FAIL'
        """)
        users = _safe_q("""
            SELECT COUNT(DISTINCT USER_NAME) AS val FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
        """)
        anomalies = _safe_q(f"""
            SELECT COUNT(*) AS val FROM {current_db}.OBSERVABILITY.ANOMALY_LOG
            WHERE DETECTED_AT >= DATEADD('hour', -24, CURRENT_TIMESTAMP()) AND ACKNOWLEDGED = FALSE
        """)
        return (
            credits.iloc[0, 0] if not credits.empty else 0,
            failed_q.iloc[0, 0] if not failed_q.empty else 0,
            users.iloc[0, 0] if not users.empty else 0,
            anomalies.iloc[0, 0] if not anomalies.empty else 0,
        )

    cr, fq, au, an = _overview_kpis()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Credits (24h)", f"{cr:,.2f}")
    k2.metric("Failed Queries (24h)", f"{int(fq):,}")
    k3.metric("Active Users (24h)", f"{int(au):,}")
    k4.metric("Anomalies (24h)", f"{int(an):,}")

    st.divider()

    # Pipeline status cards
    st.subheader("Pipeline Status")
    pc1, pc2 = st.columns(2)

    dbt_last = _safe_q(f"SELECT * FROM {current_db}.OBSERVABILITY.DBT_RUN_RESULTS ORDER BY RUN_COMPLETED_AT DESC LIMIT 1")
    dlt_last = _safe_q(f"SELECT * FROM {current_db}.OBSERVABILITY.DLT_RUN_RESULTS ORDER BY COMPLETED_AT DESC LIMIT 1")

    with pc1:
        if dbt_last.empty:
            st.warning("**dbt** — No runs recorded")
        else:
            r = dbt_last.iloc[0]
            if r["success"]:
                st.success(f"**dbt** ✅ Success · {_time_ago(r['run_completed_at'])} · {r.get('execution_time_s', 0):.1f}s")
            else:
                st.error(f"**dbt** ❌ Failed · {_time_ago(r['run_completed_at'])}")

    with pc2:
        if dlt_last.empty:
            st.warning("**dlt** — No runs recorded")
        else:
            r = dlt_last.iloc[0]
            if r["success"]:
                st.success(f"**dlt** ✅ Success · {_time_ago(r['completed_at'])} · {r.get('rows_loaded', 0):,} rows")
            else:
                st.error(f"**dlt** ❌ Failed · {_time_ago(r['completed_at'])}")

    st.divider()

    # Environment freshness matrix
    st.subheader("Environment Freshness")
    ENVS = ["DEV", "TEST", "PROD"]
    LAYERS = ["RAW", "STAGING", "ANALYTICS"]
    FRESHNESS_Q = {
        "RAW": "SELECT MAX(ts) AS v FROM (SELECT MAX(loaded_at) AS ts FROM {db}.RAW.RAW_COUNTRIES UNION ALL SELECT MAX(loaded_at) FROM {db}.RAW.RAW_WORLD_BANK_INDICATORS)",
        "STAGING": "SELECT MAX(LAST_ALTERED) AS v FROM {db}.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA='STAGING'",
        "ANALYTICS": "SELECT MAX(LAST_ALTERED) AS v FROM {db}.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA='ANALYTICS' AND TABLE_TYPE='BASE TABLE'",
    }

    @st.cache_data(ttl=300)
    def _freshness_matrix():
        results = {}
        for env in ENVS:
            results[env] = {}
            for layer, q in FRESHNESS_Q.items():
                df = _safe_q(q.format(db=env))
                results[env][layer] = df.iloc[0, 0] if not df.empty else None
        return results

    fm = _freshness_matrix()
    for env in ENVS:
        cols = st.columns([0.8, 3, 3, 3])
        cols[0].markdown(f"**{env}**")
        for i, layer in enumerate(LAYERS):
            ts = fm[env][layer]
            icon = _freshness_icon(ts)
            ago = _time_ago(ts)
            cols[i + 1].markdown(f"{icon} **{layer}** · {ago}")

    st.divider()

    # Sparklines
    st.subheader("Trends")
    sp1, sp2, sp3 = st.columns(3)

    @st.cache_data(ttl=300)
    def _sparkline_data():
        credits = _safe_q("""
            SELECT DATE_TRUNC('day', START_TIME)::DATE AS day, SUM(CREDITS_USED) AS credits
            FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
            WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            GROUP BY day ORDER BY day
        """)
        queries = _safe_q("""
            SELECT DATE_TRUNC('hour', START_TIME) AS hour, COUNT(*) AS cnt
            FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
            GROUP BY hour ORDER BY hour
        """)
        logins = _safe_q("""
            SELECT DATE_TRUNC('day', EVENT_TIMESTAMP)::DATE AS day, COUNT(*) AS cnt
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
            WHERE IS_SUCCESS = 'NO' AND EVENT_TIMESTAMP >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            GROUP BY day ORDER BY day
        """)
        return credits, queries, logins

    sp_credits, sp_queries, sp_logins = _sparkline_data()
    with sp1:
        st.caption("Credits/Day (7d)")
        if not sp_credits.empty:
            st.area_chart(sp_credits.set_index("day")["credits"], height=120)
        else:
            st.info("No data")
    with sp2:
        st.caption("Queries/Hour (24h)")
        if not sp_queries.empty:
            st.area_chart(sp_queries.set_index("hour")["cnt"], height=120)
        else:
            st.info("No data")
    with sp3:
        st.caption("Failed Logins/Day (7d)")
        if not sp_logins.empty:
            st.bar_chart(sp_logins.set_index("day")["cnt"], height=120)
        else:
            st.info("No data")


# ===================================================================
# PAGE: User & Role Activity
# ===================================================================
elif page == "👥 User & Role Activity":
    st.title("👥 User & Role Activity")
    st.caption(LATENCY_NOTE)

    @st.cache_data(ttl=300)
    def _active_users():
        return _safe_q("""
            SELECT USER_NAME, COUNT(*) AS login_count,
                   MAX(EVENT_TIMESTAMP) AS last_login,
                   MODE(REPORTED_CLIENT_TYPE) AS primary_client,
                   DATEDIFF('day', MAX(EVENT_TIMESTAMP), CURRENT_TIMESTAMP()) AS days_since_login
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
            WHERE EVENT_TIMESTAMP >= DATEADD('day', -30, CURRENT_TIMESTAMP()) AND IS_SUCCESS='YES'
            GROUP BY USER_NAME ORDER BY last_login DESC
        """)

    @st.cache_data(ttl=300)
    def _inactive_users():
        return _safe_q("""
            SELECT NAME, LOGIN_NAME, LAST_SUCCESS_LOGIN, DISABLED,
                   DATEDIFF('day', LAST_SUCCESS_LOGIN, CURRENT_TIMESTAMP()) AS days_inactive
            FROM SNOWFLAKE.ACCOUNT_USAGE.USERS
            WHERE LAST_SUCCESS_LOGIN < DATEADD('day', -30, CURRENT_TIMESTAMP()) OR LAST_SUCCESS_LOGIN IS NULL
            ORDER BY days_inactive DESC
        """)

    @st.cache_data(ttl=300)
    def _role_dist():
        return _safe_q("""
            SELECT ROLE_NAME, COUNT(*) AS query_count
            FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            GROUP BY ROLE_NAME ORDER BY query_count DESC
        """)

    st.subheader("Active Users (Last 30 Days)")
    au = _active_users()
    if au.empty:
        st.info(NO_DATA)
    else:
        st.dataframe(au, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("⚠️ Inactive Users (No login in 30+ days)")
    iu = _inactive_users()
    if iu.empty:
        st.success("All users active within 30 days")
    else:
        st.dataframe(iu, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Role Distribution (Queries, Last 7 Days)")
    rd = _role_dist()
    if not rd.empty:
        fig = px.bar(rd, x="query_count", y="role_name", orientation="h",
                     labels={"query_count": "Queries", "role_name": "Role"}, height=300)
        fig.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)


# ===================================================================
# PAGE: Warehouse Health
# ===================================================================
elif page == "🏭 Warehouse Health":
    st.title("🏭 Warehouse Health")
    st.caption(LATENCY_NOTE)

    @st.cache_data(ttl=300)
    def _wh_credits():
        return _safe_q("""
            SELECT WAREHOUSE_NAME, DATE_TRUNC('day', START_TIME)::DATE AS day,
                   SUM(CREDITS_USED) AS daily_credits
            FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
            WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            GROUP BY WAREHOUSE_NAME, day ORDER BY WAREHOUSE_NAME, day
        """)

    @st.cache_data(ttl=300)
    def _wh_queue():
        return _safe_q("""
            SELECT WAREHOUSE_NAME, DATE_TRUNC('hour', START_TIME) AS hour,
                   AVG(QUEUED_OVERLOAD_TIME)/1000 AS avg_queue_sec, COUNT(*) AS query_count
            FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP()) AND WAREHOUSE_NAME IS NOT NULL
            GROUP BY WAREHOUSE_NAME, hour ORDER BY hour
        """)

    @st.cache_data(ttl=300)
    def _wh_heatmap():
        return _safe_q("""
            SELECT WAREHOUSE_NAME, DAYOFWEEK(START_TIME) AS dow, HOUR(START_TIME) AS hour_of_day,
                   COUNT(*) AS query_count, AVG(TOTAL_ELAPSED_TIME)/1000 AS avg_elapsed_sec
            FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
            WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP()) AND WAREHOUSE_NAME IS NOT NULL
            GROUP BY WAREHOUSE_NAME, dow, hour_of_day
        """)

    st.subheader("Credit Burn Rate (Last 7 Days)")
    wc = _wh_credits()
    if wc.empty:
        st.info(NO_DATA)
    else:
        color_map = {"COMPUTE_WH": "#636EFA", "DBT_WH": "#EF553B", "DLT_WH": "#00CC96"}
        fig = px.line(wc, x="day", y="daily_credits", color="warehouse_name",
                      color_discrete_map=color_map,
                      labels={"day": "Date", "daily_credits": "Credits", "warehouse_name": "Warehouse"}, height=350)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Queue Times (Last 24h)")
    wq = _wh_queue()
    if wq.empty:
        st.info(NO_DATA)
    else:
        fig = px.bar(wq, x="hour", y="avg_queue_sec", color="warehouse_name",
                     labels={"hour": "Hour", "avg_queue_sec": "Avg Queue (sec)", "warehouse_name": "Warehouse"},
                     height=300, barmode="group")
        st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Utilization Heatmap")
    hm = _wh_heatmap()
    if not hm.empty:
        wh_list = sorted(hm["warehouse_name"].dropna().unique())
        sel_wh = st.selectbox("Warehouse", wh_list) if wh_list else None
        if sel_wh:
            wh_data = hm[hm["warehouse_name"] == sel_wh]
            pivot = wh_data.pivot_table(index="hour_of_day", columns="dow", values="query_count", fill_value=0)
            days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
            pivot.columns = [days[int(c) % 7] for c in pivot.columns]
            fig = px.imshow(pivot, labels={"x": "Day", "y": "Hour", "color": "Queries"},
                           aspect="auto", color_continuous_scale="Blues", height=400)
            st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Warehouse Comparison (Last 30 Days)")

    @st.cache_data(ttl=300)
    def _wh_30d():
        return _safe_q("""
            SELECT WAREHOUSE_NAME, SUM(CREDITS_USED) AS total_credits
            FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
            WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
            GROUP BY WAREHOUSE_NAME ORDER BY total_credits DESC
        """)

    w30 = _wh_30d()
    if not w30.empty:
        fig = px.bar(w30, x="warehouse_name", y="total_credits", color="warehouse_name",
                     color_discrete_map=color_map,
                     labels={"warehouse_name": "Warehouse", "total_credits": "Total Credits"}, height=300)
        st.plotly_chart(fig, use_container_width=True)


# ===================================================================
# PAGE: Query Performance
# ===================================================================
elif page == "🔍 Query Performance":
    st.title("🔍 Query Performance")
    st.caption(LATENCY_NOTE)

    tab_slow, tab_fail, tab_vol = st.tabs(["🐢 Slow Queries", "❌ Failed Queries", "📈 Volume"])

    with tab_slow:
        @st.cache_data(ttl=300)
        def _slow_queries():
            return _safe_q("""
                SELECT QUERY_ID, USER_NAME, WAREHOUSE_NAME, EXECUTION_STATUS,
                       TOTAL_ELAPSED_TIME/1000 AS elapsed_sec, BYTES_SCANNED, ROWS_PRODUCED,
                       LEFT(QUERY_TEXT, 200) AS query_preview, START_TIME
                FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP()) AND TOTAL_ELAPSED_TIME > 0
                ORDER BY TOTAL_ELAPSED_TIME DESC LIMIT 20
            """)

        sq = _slow_queries()
        if sq.empty:
            st.info(NO_DATA)
        else:
            st.dataframe(sq, use_container_width=True, hide_index=True)

    with tab_fail:
        @st.cache_data(ttl=300)
        def _failed_queries():
            return _safe_q("""
                SELECT QUERY_ID, USER_NAME, WAREHOUSE_NAME, ERROR_CODE, ERROR_MESSAGE,
                       LEFT(QUERY_TEXT, 200) AS query_preview, START_TIME
                FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP()) AND EXECUTION_STATUS='FAIL'
                ORDER BY START_TIME DESC LIMIT 50
            """)

        fq = _failed_queries()
        if fq.empty:
            st.success("No failed queries in the last 7 days")
        else:
            st.dataframe(fq, use_container_width=True, hide_index=True)

    with tab_vol:
        @st.cache_data(ttl=300)
        def _query_volume():
            return _safe_q("""
                SELECT DATE_TRUNC('hour', START_TIME) AS hour, WAREHOUSE_NAME, COUNT(*) AS query_count
                FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
                GROUP BY hour, WAREHOUSE_NAME ORDER BY hour
            """)

        qv = _query_volume()
        if qv.empty:
            st.info(NO_DATA)
        else:
            fig = px.line(qv, x="hour", y="query_count", color="warehouse_name",
                         labels={"hour": "Time", "query_count": "Queries", "warehouse_name": "Warehouse"},
                         height=400)
            st.plotly_chart(fig, use_container_width=True)


# ===================================================================
# PAGE: Security
# ===================================================================
elif page == "🔒 Security":
    st.title("🔒 Security")
    st.caption(LATENCY_NOTE)

    @st.cache_data(ttl=300)
    def _failed_logins_trend():
        return _safe_q("""
            SELECT DATE_TRUNC('day', EVENT_TIMESTAMP)::DATE AS day, COUNT(*) AS failed_count
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
            WHERE IS_SUCCESS='NO' AND EVENT_TIMESTAMP >= DATEADD('day', -30, CURRENT_TIMESTAMP())
            GROUP BY day ORDER BY day
        """)

    @st.cache_data(ttl=300)
    def _failed_login_detail():
        return _safe_q("""
            SELECT USER_NAME, CLIENT_IP, REPORTED_CLIENT_TYPE, ERROR_CODE, ERROR_MESSAGE, EVENT_TIMESTAMP
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
            WHERE IS_SUCCESS='NO' AND EVENT_TIMESTAMP >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            ORDER BY EVENT_TIMESTAMP DESC LIMIT 100
        """)

    @st.cache_data(ttl=300)
    def _suspicious_ips():
        return _safe_q("""
            SELECT CLIENT_IP, COUNT(*) AS fail_count,
                   MIN(EVENT_TIMESTAMP) AS first_attempt, MAX(EVENT_TIMESTAMP) AS last_attempt
            FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
            WHERE IS_SUCCESS='NO' AND EVENT_TIMESTAMP >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            GROUP BY CLIENT_IP HAVING COUNT(*) >= 5 ORDER BY fail_count DESC
        """)

    @st.cache_data(ttl=300)
    def _privilege_changes():
        return _safe_q("""
            SELECT CREATED_ON, PRIVILEGE, GRANTED_ON, NAME AS object_name, GRANTEE_NAME, GRANTED_BY
            FROM SNOWFLAKE.ACCOUNT_USAGE.GRANTS_TO_ROLES
            WHERE CREATED_ON >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            ORDER BY CREATED_ON DESC LIMIT 50
        """)

    # Alert for suspicious IPs
    sips = _suspicious_ips()
    if not sips.empty:
        st.error(f"🚨 {len(sips)} IP(s) with ≥5 failed login attempts in the last 7 days")
        st.dataframe(sips, use_container_width=True, hide_index=True)
        st.divider()

    st.subheader("Failed Logins (Last 30 Days)")
    flt = _failed_logins_trend()
    if not flt.empty:
        fig = px.bar(flt, x="day", y="failed_count", labels={"day": "Date", "failed_count": "Failed Logins"}, height=250)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.success("No failed logins in the last 30 days")

    st.divider()
    st.subheader("Failed Login Details (Last 7 Days)")
    fld = _failed_login_detail()
    if not fld.empty:
        st.dataframe(fld, use_container_width=True, hide_index=True)
    else:
        st.info("None")

    st.divider()
    st.subheader("Recent Privilege Changes (Last 7 Days)")
    pc = _privilege_changes()
    if not pc.empty:
        st.dataframe(pc, use_container_width=True, hide_index=True)
    else:
        st.info("No privilege changes")


# ===================================================================
# PAGE: Data Freshness
# ===================================================================
elif page == "⏱️ Data Freshness":
    st.title("⏱️ Data Freshness")

    sel_env = st.selectbox("Environment", ["DEV", "TEST", "PROD"])

    @st.cache_data(ttl=300)
    def _table_freshness(db: str):
        return _safe_q(f"""
            SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, ROW_COUNT, LAST_ALTERED,
                   DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) AS hours_since_update,
                   CASE
                       WHEN DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) < 24 THEN 'fresh'
                       WHEN DATEDIFF('hour', LAST_ALTERED, CURRENT_TIMESTAMP()) < 168 THEN 'aging'
                       ELSE 'stale'
                   END AS freshness_status
            FROM {db}.INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA IN ('RAW', 'STAGING', 'ANALYTICS')
            ORDER BY TABLE_SCHEMA, TABLE_NAME
        """)

    tf = _table_freshness(sel_env)
    if tf.empty:
        st.info(f"No tables found in {sel_env}")
    else:
        # Stale alerts
        stale = tf[tf["freshness_status"] == "stale"]
        if not stale.empty:
            st.warning(f"⚠️ {len(stale)} table(s) stale (>7 days since update)")

        # Add icons
        tf["status"] = tf["freshness_status"].map({"fresh": "🟢", "aging": "🟡", "stale": "🔴"})
        display = tf[["status", "table_schema", "table_name", "table_type", "row_count", "last_altered", "hours_since_update"]]
        st.dataframe(display, use_container_width=True, hide_index=True)


# ===================================================================
# PAGE: dbt Runs
# ===================================================================
elif page == "🔧 dbt Runs":
    st.title("🔧 dbt Run Observability")

    @st.cache_data(ttl=300)
    def _dbt_runs():
        return _safe_q(f"SELECT * FROM {current_db}.OBSERVABILITY.DBT_RUN_RESULTS ORDER BY RUN_COMPLETED_AT DESC LIMIT 30")

    @st.cache_data(ttl=300)
    def _dbt_slowest():
        return _safe_q(f"""
            SELECT m.NODE_NAME, m.NODE_TYPE, AVG(m.EXECUTION_TIME_S) AS avg_time_s, COUNT(*) AS run_count
            FROM {current_db}.OBSERVABILITY.DBT_MODEL_RESULTS m
            JOIN (SELECT RUN_ID FROM {current_db}.OBSERVABILITY.DBT_RUN_RESULTS
                  WHERE COMMAND='run' ORDER BY RUN_COMPLETED_AT DESC LIMIT 10) r ON m.RUN_ID=r.RUN_ID
            WHERE m.NODE_TYPE='model'
            GROUP BY m.NODE_NAME, m.NODE_TYPE ORDER BY avg_time_s DESC LIMIT 10
        """)

    @st.cache_data(ttl=300)
    def _dbt_failed_tests():
        return _safe_q(f"""
            SELECT m.RUN_ID, m.NODE_NAME, m.STATUS, m.ERROR_MESSAGE, m.INSERTED_AT
            FROM {current_db}.OBSERVABILITY.DBT_MODEL_RESULTS m
            WHERE m.NODE_TYPE='test' AND m.STATUS IN ('fail','error')
              AND m.INSERTED_AT >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            ORDER BY m.INSERTED_AT DESC
        """)

    runs = _dbt_runs()

    # Last run status card
    if not runs.empty:
        last = runs.iloc[0]
        if last["success"]:
            st.success(f"✅ Last dbt run **succeeded** · {_time_ago(last['run_completed_at'])} · {last.get('execution_time_s', 0):.1f}s · Target: {last.get('target_name', '—')}")
        else:
            st.error(f"❌ Last dbt run **failed** · {_time_ago(last['run_completed_at'])} · Target: {last.get('target_name', '—')}")
    else:
        st.warning("No dbt runs recorded yet")

    st.divider()
    st.subheader("Run History")
    if not runs.empty:
        st.dataframe(runs, use_container_width=True, hide_index=True)

        # Success rate donut
        success_count = (runs["success"] == True).sum()
        fail_count = (runs["success"] == False).sum()
        if success_count + fail_count > 0:
            fig = px.pie(values=[success_count, fail_count], names=["Success", "Failure"],
                        hole=0.4, color_discrete_sequence=["#00CC96", "#EF553B"])
            st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Slowest Models (Avg, Last 10 Runs)")
    slow_m = _dbt_slowest()
    if not slow_m.empty:
        fig = px.bar(slow_m, x="avg_time_s", y="node_name", orientation="h",
                     labels={"avg_time_s": "Avg Time (s)", "node_name": "Model"}, height=350)
        fig.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No model data")

    st.divider()
    st.subheader("Failed Tests (Last 7 Days)")
    ft = _dbt_failed_tests()
    if not ft.empty:
        st.dataframe(ft, use_container_width=True, hide_index=True)
    else:
        st.success("All tests passing")


# ===================================================================
# PAGE: dlt Runs
# ===================================================================
elif page == "📥 dlt Runs":
    st.title("📥 dlt Run Observability")

    @st.cache_data(ttl=300)
    def _dlt_last_per_pipeline():
        return _safe_q(f"""
            SELECT * FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY PIPELINE_NAME ORDER BY COMPLETED_AT DESC) AS rn
                FROM {current_db}.OBSERVABILITY.DLT_RUN_RESULTS
            ) WHERE rn = 1
        """)

    @st.cache_data(ttl=300)
    def _dlt_history():
        return _safe_q(f"SELECT * FROM {current_db}.OBSERVABILITY.DLT_RUN_RESULTS ORDER BY COMPLETED_AT DESC LIMIT 30")

    @st.cache_data(ttl=300)
    def _dlt_errors():
        return _safe_q(f"SELECT * FROM {current_db}.OBSERVABILITY.DLT_RUN_RESULTS WHERE SUCCESS=FALSE ORDER BY COMPLETED_AT DESC LIMIT 20")

    # Status cards per pipeline
    lpp = _dlt_last_per_pipeline()
    if not lpp.empty:
        cols = st.columns(len(lpp))
        for i, (_, r) in enumerate(lpp.iterrows()):
            with cols[i]:
                name = r["pipeline_name"]
                if r["success"]:
                    st.success(f"**{name}** ✅ {r.get('rows_loaded', 0):,} rows · {_time_ago(r['completed_at'])}")
                else:
                    st.error(f"**{name}** ❌ Failed · {_time_ago(r['completed_at'])}")
    else:
        st.warning("No dlt runs recorded yet")

    st.divider()
    st.subheader("Run History")
    hist = _dlt_history()
    if not hist.empty:
        st.dataframe(hist.drop(columns=["rn"], errors="ignore"), use_container_width=True, hide_index=True)

        # Row count trend
        st.subheader("Rows Loaded Over Time")
        trend = hist[hist["success"] == True].copy()
        if not trend.empty:
            fig = px.line(trend, x="completed_at", y="rows_loaded", color="pipeline_name",
                         labels={"completed_at": "Time", "rows_loaded": "Rows", "pipeline_name": "Pipeline"},
                         height=300)
            st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Error Log")
    errs = _dlt_errors()
    if not errs.empty:
        st.dataframe(errs, use_container_width=True, hide_index=True)
    else:
        st.success("No failed dlt runs")


# ===================================================================
# PAGE: Storage
# ===================================================================
elif page == "💾 Storage":
    st.title("💾 Storage")
    st.caption(LATENCY_NOTE)

    @st.cache_data(ttl=300)
    def _db_storage():
        return _safe_q("""
            SELECT DATABASE_NAME,
                   AVERAGE_DATABASE_BYTES / POWER(1024,3) AS active_gb,
                   AVERAGE_FAILSAFE_BYTES / POWER(1024,3) AS failsafe_gb
            FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY
            WHERE USAGE_DATE = (SELECT MAX(USAGE_DATE) FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY)
            ORDER BY active_gb DESC
        """)

    @st.cache_data(ttl=300)
    def _storage_trend():
        return _safe_q("""
            SELECT USAGE_DATE, DATABASE_NAME, AVERAGE_DATABASE_BYTES / POWER(1024,3) AS active_gb
            FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY
            WHERE USAGE_DATE >= DATEADD('day', -90, CURRENT_DATE()) ORDER BY USAGE_DATE
        """)

    @st.cache_data(ttl=300)
    def _top_tables():
        return _safe_q("""
            SELECT TABLE_CATALOG, TABLE_SCHEMA, TABLE_NAME,
                   ACTIVE_BYTES / POWER(1024,2) AS active_mb,
                   TIME_TRAVEL_BYTES / POWER(1024,2) AS time_travel_mb,
                   FAILSAFE_BYTES / POWER(1024,2) AS failsafe_mb
            FROM SNOWFLAKE.ACCOUNT_USAGE.TABLE_STORAGE_METRICS
            WHERE ACTIVE_BYTES > 0 ORDER BY ACTIVE_BYTES DESC LIMIT 20
        """)

    st.subheader("Database Storage (Latest)")
    dbs = _db_storage()
    if not dbs.empty:
        st.dataframe(dbs.style.format({"active_gb": "{:.4f}", "failsafe_gb": "{:.4f}"}),
                     use_container_width=True, hide_index=True)
    else:
        st.info(NO_DATA)

    st.divider()
    st.subheader("Growth Trend (Last 90 Days)")
    trend = _storage_trend()
    if not trend.empty:
        fig = px.line(trend, x="usage_date", y="active_gb", color="database_name",
                     labels={"usage_date": "Date", "active_gb": "Storage (GB)", "database_name": "Database"}, height=350)
        st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Top 20 Tables by Size")
    tt = _top_tables()
    if not tt.empty:
        fig = px.bar(tt.head(20), x="active_mb", y="table_name", orientation="h",
                     color="table_catalog",
                     labels={"active_mb": "Size (MB)", "table_name": "Table", "table_catalog": "Database"},
                     height=500)
        fig.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)


# ===================================================================
# PAGE: AI Anomalies
# ===================================================================
elif page == "🤖 AI Anomalies":
    st.title("🤖 Cortex AI Anomaly Detection")

    # Show active anomalies
    @st.cache_data(ttl=60)
    def _active_anomalies():
        return _safe_q(f"""
            SELECT ANOMALY_ID, DETECTED_AT, CATEGORY, SEVERITY, SUMMARY, ACKNOWLEDGED
            FROM {current_db}.OBSERVABILITY.ANOMALY_LOG
            WHERE ACKNOWLEDGED = FALSE AND DETECTED_AT >= DATEADD('day', -7, CURRENT_TIMESTAMP())
            ORDER BY DETECTED_AT DESC
        """)

    anomalies = _active_anomalies()
    if not anomalies.empty:
        st.warning(f"🚨 {len(anomalies)} active anomaly(ies)")
        for _, a in anomalies.iterrows():
            sev_icon = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(a["severity"], "⚪")
            with st.expander(f"{sev_icon} [{a['category']}] {a['summary']}", expanded=a["severity"] == "high"):
                st.write(f"**Detected:** {a['detected_at']}")
                st.write(f"**Severity:** {a['severity']}")
                if st.button(f"Acknowledge", key=f"ack_{a['anomaly_id']}"):
                    session.sql(
                        f"UPDATE {current_db}.OBSERVABILITY.ANOMALY_LOG SET ACKNOWLEDGED=TRUE WHERE ANOMALY_ID='{_esc(a['anomaly_id'])}'"
                    ).collect()
                    st.success("Acknowledged!")
                    st.cache_data.clear()
    else:
        st.success("No active anomalies")

    st.divider()

    if st.button("🔍 Run Anomaly Detection", type="primary"):
        with st.spinner("Gathering metrics and running Cortex analysis..."):
            try:
                metrics_df = _safe_q("""
                    WITH credit_stats AS (
                        SELECT WAREHOUSE_NAME, SUM(CREDITS_USED) AS credits_24h
                        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
                        WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
                        GROUP BY WAREHOUSE_NAME
                    ),
                    credit_baseline AS (
                        SELECT WAREHOUSE_NAME, AVG(daily_credits) AS avg_daily_credits, STDDEV(daily_credits) AS stddev_daily_credits
                        FROM (
                            SELECT WAREHOUSE_NAME, DATE_TRUNC('day', START_TIME) AS day, SUM(CREDITS_USED) AS daily_credits
                            FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
                            WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
                              AND START_TIME < DATEADD('hour', -24, CURRENT_TIMESTAMP())
                            GROUP BY WAREHOUSE_NAME, day
                        ) GROUP BY WAREHOUSE_NAME
                    ),
                    failed_queries AS (
                        SELECT COUNT(*) AS fail_count_24h,
                               (SELECT COUNT(*) FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                                WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP())) AS total_count_24h
                        FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
                        WHERE START_TIME >= DATEADD('hour', -24, CURRENT_TIMESTAMP()) AND EXECUTION_STATUS='FAIL'
                    ),
                    failed_logins AS (
                        SELECT COUNT(*) AS failed_login_count_24h
                        FROM SNOWFLAKE.ACCOUNT_USAGE.LOGIN_HISTORY
                        WHERE IS_SUCCESS='NO' AND EVENT_TIMESTAMP >= DATEADD('hour', -24, CURRENT_TIMESTAMP())
                    )
                    SELECT OBJECT_CONSTRUCT(
                        'credit_usage', (SELECT ARRAY_AGG(OBJECT_CONSTRUCT('warehouse', cs.WAREHOUSE_NAME, 'credits_24h', cs.credits_24h, 'avg_30d', cb.avg_daily_credits, 'stddev_30d', cb.stddev_daily_credits)) FROM credit_stats cs LEFT JOIN credit_baseline cb ON cs.WAREHOUSE_NAME=cb.WAREHOUSE_NAME),
                        'failed_queries', (SELECT OBJECT_CONSTRUCT('count_24h', fail_count_24h, 'total_24h', total_count_24h, 'failure_rate', DIV0(fail_count_24h, total_count_24h)) FROM failed_queries),
                        'failed_logins', (SELECT failed_login_count_24h FROM failed_logins)
                    ) AS metrics_snapshot
                """)

                if metrics_df.empty:
                    st.info(NO_DATA)
                else:
                    metrics_json = str(metrics_df.iloc[0, 0])

                    prompt = f"""You are a Snowflake observability analyst. Analyze these metrics and report any anomalies.
For each anomaly found, respond with EXACTLY this JSON format (array of objects):
[{{"category": "<credit_spike|query_failure_rate|login_anomaly|stale_data>", "severity": "<low|medium|high>", "summary": "<one sentence>"}}]
If nothing is anomalous, respond with: []

Metrics: {metrics_json}"""

                    result = session.sql(
                        f"SELECT SNOWFLAKE.CORTEX.COMPLETE('llama3.1-70b', '{_esc(prompt)}') AS analysis"
                    ).to_pandas()

                    analysis = result.iloc[0, 0] if not result.empty else "[]"
                    st.subheader("Analysis Result")
                    st.info(analysis)

                    # Try to parse and log anomalies
                    try:
                        # Extract JSON array from response
                        start = analysis.find("[")
                        end = analysis.rfind("]") + 1
                        if start >= 0 and end > start:
                            anomaly_list = json.loads(analysis[start:end])
                            for anom in anomaly_list:
                                aid = str(uuid.uuid4())
                                cat = _esc(anom.get("category", "unknown"))
                                sev = _esc(anom.get("severity", "low"))
                                summ = _esc(anom.get("summary", ""))
                                details = _esc(metrics_json)
                                session.sql(
                                    f"""INSERT INTO {current_db}.OBSERVABILITY.ANOMALY_LOG
                                        (ANOMALY_ID, DETECTED_AT, CATEGORY, SEVERITY, SUMMARY, DETAILS, ACKNOWLEDGED)
                                        VALUES ('{aid}', CURRENT_TIMESTAMP(), '{cat}', '{sev}', '{summ}', PARSE_JSON('{details}'), FALSE)"""
                                ).collect()
                            if anomaly_list:
                                st.success(f"Logged {len(anomaly_list)} anomaly(ies)")
                                st.cache_data.clear()
                            else:
                                st.success("No anomalies detected ✅")
                    except (json.JSONDecodeError, Exception) as e:
                        st.caption(f"Could not parse structured anomalies: {e}")

            except Exception as e:
                st.error(f"Cortex AI error: {e}")
    else:
        st.caption("Click above to analyze the last 24h of metrics with Cortex AI")

    st.divider()
    st.subheader("Anomaly History (Last 30 Days)")

    @st.cache_data(ttl=300)
    def _anomaly_history():
        return _safe_q(f"""
            SELECT DATE_TRUNC('day', DETECTED_AT)::DATE AS day, SEVERITY, COUNT(*) AS cnt
            FROM {current_db}.OBSERVABILITY.ANOMALY_LOG
            WHERE DETECTED_AT >= DATEADD('day', -30, CURRENT_TIMESTAMP())
            GROUP BY day, SEVERITY ORDER BY day
        """)

    ah = _anomaly_history()
    if not ah.empty:
        fig = px.bar(ah, x="day", y="cnt", color="severity",
                     color_discrete_map={"high": "#EF553B", "medium": "#FECB52", "low": "#636EFA"},
                     labels={"day": "Date", "cnt": "Anomalies", "severity": "Severity"}, height=300)
        st.plotly_chart(fig, use_container_width=True)
