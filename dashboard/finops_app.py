# Streamlit in Snowflake (SiS) — FinOps Intelligence Dashboard
"""
FinOps Intelligence Dashboard
------------------------------
Snowflake cost management: credits by warehouse, query costs, storage,
spend by dimension, and Cortex AI recommendations.

Uses SNOWFLAKE.ACCOUNT_USAGE views (up to 2h latency).
"""

import streamlit as st
import plotly.express as px
import pandas as pd
from snowflake.snowpark.context import get_active_session

session = get_active_session()
current_db = session.sql("SELECT CURRENT_DATABASE()").collect()[0][0]

st.set_page_config(page_title="FinOps Intelligence", layout="wide")

CREDIT_RATE = 2.00  # USD per credit
STORAGE_RATE_TB = 23.00  # USD per TB per month
NO_DATA_MSG = "⏳ No metering data available yet — ACCOUNT_USAGE views populate within 2 hours of activity."


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

@st.cache_data(ttl=600)
def load_mtd_metering() -> pd.DataFrame:
    return session.sql("""
        SELECT
            WAREHOUSE_NAME,
            SUM(CREDITS_USED) AS credits_used
        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE START_TIME >= DATE_TRUNC('month', CURRENT_TIMESTAMP())
        GROUP BY 1
        ORDER BY 2 DESC
    """).to_pandas()


@st.cache_data(ttl=600)
def load_today_metering() -> pd.DataFrame:
    return session.sql("""
        SELECT SUM(CREDITS_USED) AS credits_today
        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE START_TIME >= DATE_TRUNC('day', CURRENT_TIMESTAMP())
    """).to_pandas()


@st.cache_data(ttl=600)
def load_warehouse_timeseries() -> pd.DataFrame:
    return session.sql("""
        SELECT WAREHOUSE_NAME,
               DATE_TRUNC('day', START_TIME)::DATE AS day,
               SUM(CREDITS_USED) AS credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
        GROUP BY 1, 2
        ORDER BY 2, 1
    """).to_pandas()


@st.cache_data(ttl=600)
def load_query_costs() -> pd.DataFrame:
    return session.sql("""
        SELECT USER_NAME, WAREHOUSE_NAME, QUERY_TYPE,
               COUNT(*) AS query_count,
               AVG(EXECUTION_TIME)/1000 AS avg_exec_sec,
               SUM(CREDITS_USED_CLOUD_SERVICES) AS total_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
        WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
        GROUP BY 1, 2, 3
        ORDER BY total_credits DESC NULLS LAST
        LIMIT 50
    """).to_pandas()


@st.cache_data(ttl=600)
def load_storage() -> pd.DataFrame:
    df = session.sql("""
        SELECT DATABASE_NAME,
               USAGE_DATE,
               AVERAGE_DATABASE_BYTES / 1e9 AS storage_gb
        FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASE_STORAGE_USAGE_HISTORY
        WHERE USAGE_DATE >= DATEADD('day', -30, CURRENT_DATE())
        ORDER BY USAGE_DATE, DATABASE_NAME
    """).to_pandas()
    df.columns = df.columns.str.lower()
    df["est_monthly_cost"] = df["storage_gb"] / 1e3 * STORAGE_RATE_TB
    return df


@st.cache_data(ttl=600)
def load_spend_by_user() -> pd.DataFrame:
    return session.sql("""
        SELECT USER_NAME,
               SUM(CREDITS_USED_CLOUD_SERVICES) AS total_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
        WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
        GROUP BY 1
        ORDER BY 2 DESC NULLS LAST
    """).to_pandas()


@st.cache_data(ttl=600)
def load_spend_by_warehouse() -> pd.DataFrame:
    return session.sql("""
        SELECT WAREHOUSE_NAME,
               SUM(CREDITS_USED) AS total_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
        WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
        GROUP BY 1
        ORDER BY 2 DESC
    """).to_pandas()


@st.cache_data(ttl=600)
def load_spend_by_role() -> pd.DataFrame:
    return session.sql("""
        SELECT ROLE_NAME,
               SUM(CREDITS_USED_CLOUD_SERVICES) AS total_credits
        FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
        WHERE START_TIME >= DATEADD('day', -30, CURRENT_TIMESTAMP())
        GROUP BY 1
        ORDER BY 2 DESC NULLS LAST
    """).to_pandas()


def _safe_cols(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = df.columns.str.lower()
    return df


# ---------------------------------------------------------------------------
# 1. Header + KPI row
# ---------------------------------------------------------------------------

st.title("💰 FinOps Intelligence Dashboard")
st.caption(f"Snowflake cost management · {current_db} environment · ACCOUNT_USAGE views (up to 2h latency)")

mtd = _safe_cols(load_mtd_metering())
today_df = _safe_cols(load_today_metering())

if mtd.empty:
    st.info(NO_DATA_MSG)
else:
    total_credits = mtd["credits_used"].sum()
    est_cost = total_credits * CREDIT_RATE
    _ct = today_df["credits_today"].iloc[0] if not today_df.empty else None
    credits_today = _ct if pd.notna(_ct) else 0
    top_wh = mtd.iloc[0]["warehouse_name"] if len(mtd) > 0 else "—"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Credits Used (MTD)", f"{total_credits:,.2f}")
    k2.metric("Est. Cost (MTD)", f"${est_cost:,.2f}")
    k3.metric("Credits Today", f"{credits_today:,.2f}")
    k4.metric("Top Warehouse", top_wh)

st.divider()

# ---------------------------------------------------------------------------
# 2. Credits by Warehouse (time series)
# ---------------------------------------------------------------------------

st.subheader("📈 Credits by Warehouse (Last 30 Days)")

wh_ts = _safe_cols(load_warehouse_timeseries())

if wh_ts.empty:
    st.info(NO_DATA_MSG)
else:
    # Highlight key warehouses with specific colors
    color_map = {"COMPUTE_WH": "#636EFA", "DBT_WH": "#EF553B", "DLT_WH": "#00CC96"}
    fig_ts = px.line(
        wh_ts,
        x="day",
        y="credits",
        color="warehouse_name",
        color_discrete_map=color_map,
        labels={"day": "Date", "credits": "Credits", "warehouse_name": "Warehouse"},
        height=400,
    )
    fig_ts.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.02))
    st.plotly_chart(fig_ts, use_container_width=True)

st.divider()

# ---------------------------------------------------------------------------
# 3. Query Cost Breakdown
# ---------------------------------------------------------------------------

st.subheader("🔍 Query Cost Breakdown (Last 7 Days)")

qc = _safe_cols(load_query_costs())

if qc.empty:
    st.info(NO_DATA_MSG)
else:
    fc1, fc2, fc3 = st.columns(3)
    with fc1:
        users = ["All"] + sorted(qc["user_name"].dropna().unique().tolist())
        sel_user = st.selectbox("User", users)
    with fc2:
        whs = ["All"] + sorted(qc["warehouse_name"].dropna().unique().tolist())
        sel_wh = st.selectbox("Warehouse", whs)
    with fc3:
        qtypes = ["All"] + sorted(qc["query_type"].dropna().unique().tolist())
        sel_qt = st.selectbox("Query Type", qtypes)

    filtered = qc.copy()
    if sel_user != "All":
        filtered = filtered[filtered["user_name"] == sel_user]
    if sel_wh != "All":
        filtered = filtered[filtered["warehouse_name"] == sel_wh]
    if sel_qt != "All":
        filtered = filtered[filtered["query_type"] == sel_qt]

    st.dataframe(
        filtered.style.format({
            "query_count": "{:,.0f}",
            "avg_exec_sec": "{:.2f}",
            "total_credits": "{:.6f}",
        }),
        use_container_width=True,
        hide_index=True,
    )

st.divider()

# ---------------------------------------------------------------------------
# 4. Storage Costs
# ---------------------------------------------------------------------------

st.subheader("💾 Storage Costs (Last 30 Days)")

storage = load_storage()

if storage.empty:
    st.info(NO_DATA_MSG)
else:
    col_chart, col_table = st.columns([2, 1])

    with col_chart:
        fig_stor = px.area(
            storage,
            x="usage_date",
            y="storage_gb",
            color="database_name",
            labels={"usage_date": "Date", "storage_gb": "Storage (GB)", "database_name": "Database"},
            height=350,
        )
        st.plotly_chart(fig_stor, use_container_width=True)

    with col_table:
        latest = storage.loc[storage.groupby("database_name")["usage_date"].idxmax()]
        latest_display = latest[["database_name", "storage_gb", "est_monthly_cost"]].copy()
        latest_display.columns = ["Database", "Storage (GB)", "Est. Monthly Cost"]
        st.dataframe(
            latest_display.style.format({
                "Storage (GB)": "{:.3f}",
                "Est. Monthly Cost": "${:.4f}",
            }),
            use_container_width=True,
            hide_index=True,
        )

st.divider()

# ---------------------------------------------------------------------------
# 5. Spend by Dimension (tabs)
# ---------------------------------------------------------------------------

st.subheader("📊 Spend by Dimension (Last 30 Days)")

tab_user, tab_wh, tab_role = st.tabs(["By User", "By Warehouse", "By Role"])


def _dimension_tab(df: pd.DataFrame, dim_col: str, label: str):
    """Render bar chart + table for a spend dimension."""
    if df.empty:
        st.info(NO_DATA_MSG)
        return
    fig = px.bar(
        df.head(15),
        x="total_credits",
        y=dim_col,
        orientation="h",
        labels={"total_credits": "Credits", dim_col: label},
        height=max(250, len(df.head(15)) * 30),
        color_discrete_sequence=["#636EFA"],
    )
    fig.update_layout(yaxis={"categoryorder": "total ascending"})
    st.plotly_chart(fig, use_container_width=True)
    st.dataframe(
        df.style.format({"total_credits": "{:.6f}"}),
        use_container_width=True,
        hide_index=True,
    )


with tab_user:
    _dimension_tab(_safe_cols(load_spend_by_user()), "user_name", "User")

with tab_wh:
    _dimension_tab(_safe_cols(load_spend_by_warehouse()), "warehouse_name", "Warehouse")

with tab_role:
    _dimension_tab(_safe_cols(load_spend_by_role()), "role_name", "Role")

st.divider()

# ---------------------------------------------------------------------------
# 6. Cortex AI Recommendations
# ---------------------------------------------------------------------------

st.subheader("🤖 Cortex AI Cost Recommendations")

if st.button("Generate Recommendations", type="primary"):
    with st.spinner("Analyzing usage patterns with Cortex AI..."):
        try:
            summary_df = session.sql("""
                SELECT WAREHOUSE_NAME,
                       SUM(CREDITS_USED) AS total_credits,
                       AVG(CREDITS_USED) AS avg_daily_credits,
                       COUNT(*) AS active_days
                FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY
                WHERE START_TIME >= DATEADD('day', -7, CURRENT_TIMESTAMP())
                GROUP BY 1
                ORDER BY 2 DESC
            """).to_pandas()

            if summary_df.empty:
                st.info(NO_DATA_MSG)
            else:
                summary_text = summary_df.to_string(index=False)
                prompt = f"""You are a Snowflake FinOps expert. Here is the last 7 days of warehouse usage:

{summary_text}

Our warehouses: COMPUTE_WH (analytics/Streamlit), DBT_WH (dbt transforms), DLT_WH (dlt ingestion).
Credit rate: $2.00/credit.

Identify: (1) top cost drivers, (2) warehouses that could be downsized or auto-suspended sooner,
(3) any unusual spending patterns, (4) 3 specific actionable recommendations to reduce costs.
Be concise and specific."""

                result = session.sql(
                    "SELECT SNOWFLAKE.CORTEX.COMPLETE('llama3.1-70b', ?) AS recommendation",
                    params=[prompt]
                ).to_pandas()

                recommendation = result.iloc[0, 0] if not result.empty else "No recommendation generated."
                st.info(recommendation)

        except Exception as e:
            st.error(f"Cortex AI error: {e}")
else:
    st.caption("Click above to analyze your last 7 days of usage and get AI-powered cost optimization tips.")
