"""
Global Development Dashboard
-----------------------------
Streamlit app powered by Snowflake analytics tables in DEV.ANALYTICS.

Run:
  set -a && source ~/workflows/.env && set +a
  streamlit run app.py
"""

import os
from datetime import datetime, timezone
import streamlit as st
import plotly.express as px
import snowflake.connector
import pandas as pd

st.set_page_config(page_title="Global Development Dashboard", layout="wide")


# ---------------------------------------------------------------------------
# Snowflake connection
# ---------------------------------------------------------------------------

def get_connection():
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        password=os.environ["SNOWFLAKE_PASSWORD"],
        role=os.environ.get("SNOWFLAKE_ROLE", "ACCOUNTADMIN"),
        warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH"),
        database="DEV",
        schema="ANALYTICS",
    )


@st.cache_data(ttl=3600)
def load_countries() -> pd.DataFrame:
    conn = get_connection()
    df = pd.read_sql("SELECT * FROM DEV.ANALYTICS.FCT_COUNTRY_INDICATORS", conn)
    conn.close()
    df.columns = df.columns.str.lower()
    return df


@st.cache_data(ttl=3600)
def load_regions() -> pd.DataFrame:
    conn = get_connection()
    df = pd.read_sql("SELECT * FROM DEV.ANALYTICS.AGG_REGION_DEVELOPMENT", conn)
    conn.close()
    df.columns = df.columns.str.lower()
    return df


FRESHNESS_QUERIES = {
    "RAW": """
        SELECT MAX(ts) AS last_loaded FROM (
            SELECT MAX(loaded_at) AS ts FROM {db}.RAW.RAW_COUNTRIES
            UNION ALL
            SELECT MAX(loaded_at) FROM {db}.RAW.RAW_WORLD_BANK_INDICATORS
        )
    """,
    "STAGING": """
        SELECT MAX(LAST_ALTERED) AS last_loaded
        FROM {db}.INFORMATION_SCHEMA.TABLES
        WHERE TABLE_SCHEMA = 'STAGING'
    """,
    "ANALYTICS": """
        SELECT MAX(LAST_ALTERED) AS last_loaded
        FROM {db}.INFORMATION_SCHEMA.TABLES
        WHERE TABLE_SCHEMA = 'ANALYTICS' AND TABLE_TYPE = 'BASE TABLE'
    """,
}

ENVS = ["DEV", "TEST", "PROD"]


def _time_ago(ts) -> str:
    """Format a timestamp as relative time string."""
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


def _freshness_color(ts) -> str:
    """Return green/yellow/red based on age."""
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


@st.cache_data(ttl=300)
def load_freshness() -> dict:
    """Load freshness timestamps for all layers and environments."""
    conn = get_connection()
    results = {}
    for env in ENVS:
        results[env] = {}
        for layer, query in FRESHNESS_QUERIES.items():
            try:
                df = pd.read_sql(query.format(db=env), conn)
                val = df.iloc[0, 0] if len(df) > 0 else None
                results[env][layer] = val
            except Exception:
                results[env][layer] = None
    conn.close()
    return results


# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

countries = load_countries()
regions = load_regions()

st.title("🌍 Global Development Dashboard")
st.caption("Data: World Bank indicators + REST Countries · Snowflake DEV.ANALYTICS")

# ---------------------------------------------------------------------------
# 1. KPI row
# ---------------------------------------------------------------------------

k1, k2, k3, k4 = st.columns(4)
k1.metric("Countries", f"{len(countries):,}")
k2.metric("Avg GDP/Capita", f"${countries['gdp_per_capita'].mean():,.0f}")
k3.metric("Avg Life Expectancy", f"{countries['life_expectancy'].mean():.1f} yrs")
k4.metric("Avg Under-5 Mortality", f"{countries['mortality_rate_under5'].mean():.1f}")

st.divider()

# ---------------------------------------------------------------------------
# Pipeline Freshness
# ---------------------------------------------------------------------------

st.subheader("⏱️ Pipeline Freshness")

freshness = load_freshness()

for env in ENVS:
    cols = st.columns([0.8, 3, 3, 3])
    cols[0].markdown(f"**{env}**")
    for i, layer in enumerate(["RAW", "STAGING", "ANALYTICS"]):
        ts = freshness[env][layer]
        icon = _freshness_color(ts)
        ago = _time_ago(ts)
        if ts is not None and not pd.isna(ts):
            if isinstance(ts, str):
                ts = pd.Timestamp(ts)
            fmt = ts.strftime("%b %d, %Y %I:%M %p")
        else:
            fmt = "No data"
        cols[i + 1].markdown(f"{icon} **{layer}** · {fmt} ({ago})")

st.divider()

# ---------------------------------------------------------------------------
# 2. Regional summary table
# ---------------------------------------------------------------------------

st.subheader("📊 Regional Summary")

region_display = regions.sort_values("avg_gdp_per_capita", ascending=False).copy()
region_display = region_display.rename(columns={
    "region": "Region",
    "subregion": "Subregion",
    "country_count": "Countries",
    "avg_gdp_per_capita": "Avg GDP/Capita",
    "avg_life_expectancy": "Avg Life Exp",
    "avg_mortality_rate": "Avg Mortality (U5)",
    "avg_literacy_rate": "Avg Literacy %",
    "total_population": "Total Pop",
    "avg_population_density": "Avg Pop Density",
})

st.dataframe(
    region_display.style.format({
        "Avg GDP/Capita": "${:,.0f}",
        "Avg Life Exp": "{:.1f} yrs",
        "Avg Mortality (U5)": "{:.1f}",
        "Avg Literacy %": "{:.1f}%",
        "Total Pop": "{:,.0f}",
        "Avg Pop Density": "{:.1f}",
    }),
    use_container_width=True,
    hide_index=True,
)

st.divider()

# ---------------------------------------------------------------------------
# 3. GDP per capita by region (horizontal bar)
# ---------------------------------------------------------------------------

col_left, col_right = st.columns(2)

with col_left:
    st.subheader("💰 GDP per Capita by Subregion")
    region_gdp = regions.dropna(subset=["avg_gdp_per_capita"]).sort_values("avg_gdp_per_capita")
    fig_bar = px.bar(
        region_gdp,
        x="avg_gdp_per_capita",
        y="subregion",
        color="region",
        orientation="h",
        labels={"avg_gdp_per_capita": "Avg GDP/Capita (USD)", "subregion": "", "region": "Region"},
        height=500,
    )
    fig_bar.update_layout(showlegend=True, yaxis={"categoryorder": "total ascending"})
    st.plotly_chart(fig_bar, use_container_width=True)

# ---------------------------------------------------------------------------
# 4. Life expectancy vs GDP scatter
# ---------------------------------------------------------------------------

with col_right:
    st.subheader("🔬 Life Expectancy vs GDP per Capita")
    scatter_df = countries.dropna(subset=["gdp_per_capita", "life_expectancy"]).copy()
    scatter_df["population"] = scatter_df["population"].fillna(1)
    fig_scatter = px.scatter(
        scatter_df,
        x="gdp_per_capita",
        y="life_expectancy",
        color="region",
        size="population",
        size_max=40,
        hover_name="name",
        hover_data={"gdp_per_capita": ":$,.0f", "life_expectancy": ":.1f", "population": ":,.0f"},
        log_x=True,
        labels={"gdp_per_capita": "GDP per Capita (USD, log)", "life_expectancy": "Life Expectancy (yrs)", "region": "Region"},
        height=500,
    )
    st.plotly_chart(fig_scatter, use_container_width=True)

st.divider()

# ---------------------------------------------------------------------------
# 5. Income bucket distribution
# ---------------------------------------------------------------------------

col_pie, col_spacer = st.columns([1, 1])

with col_pie:
    st.subheader("🥧 Countries by Income Bucket")
    bucket_counts = countries["gdp_bucket"].value_counts().reset_index()
    bucket_counts.columns = ["bucket", "count"]
    fig_pie = px.pie(
        bucket_counts,
        values="count",
        names="bucket",
        hole=0.4,
        color_discrete_sequence=px.colors.qualitative.Set2,
    )
    fig_pie.update_traces(textposition="inside", textinfo="percent+label")
    st.plotly_chart(fig_pie, use_container_width=True)

# ---------------------------------------------------------------------------
# 6. Country explorer
# ---------------------------------------------------------------------------

st.divider()
st.subheader("🔎 Country Explorer")

filter_col1, filter_col2 = st.columns(2)
with filter_col1:
    sel_regions = st.multiselect("Filter by Region", options=sorted(countries["region"].dropna().unique()))
with filter_col2:
    sel_buckets = st.multiselect("Filter by Income Bucket", options=sorted(countries["gdp_bucket"].dropna().unique()))

explorer_df = countries.copy()
if sel_regions:
    explorer_df = explorer_df[explorer_df["region"].isin(sel_regions)]
if sel_buckets:
    explorer_df = explorer_df[explorer_df["gdp_bucket"].isin(sel_buckets)]

display_cols = ["name", "cca3", "region", "subregion", "capital", "population",
                "gdp_per_capita", "life_expectancy", "mortality_rate_under5",
                "literacy_rate", "population_density", "gdp_bucket"]
available_cols = [c for c in display_cols if c in explorer_df.columns]

st.dataframe(
    explorer_df[available_cols].style.format({
        "population": "{:,.0f}",
        "gdp_per_capita": "${:,.0f}",
        "life_expectancy": "{:.1f}",
        "mortality_rate_under5": "{:.1f}",
        "literacy_rate": "{:.1f}%",
        "population_density": "{:.1f}",
    }, na_rep="—"),
    use_container_width=True,
    hide_index=True,
    height=500,
)

st.caption(f"Showing {len(explorer_df)} of {len(countries)} countries")
