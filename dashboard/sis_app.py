# Streamlit in Snowflake (SiS) version — uses active session context
"""
Global Development Dashboard (SiS)
------------------------------------
Runs natively inside Snowflake. No external connector or credentials needed.
"""

from datetime import datetime, timezone
import decimal
import json
import streamlit as st
import plotly.express as px
import pandas as pd
import _snowflake
import traceback as _tb
from snowflake.snowpark.context import get_active_session

session = get_active_session()
current_db = session.sql("SELECT CURRENT_DATABASE()").collect()[0][0]


def _safe_run(fn):
    try:
        return fn()
    except Exception as e:
        st.error(f"Startup error: {type(e).__name__}: {e}")
        st.code(_tb.format_exc())
        st.stop()


def _coerce_decimals(df: pd.DataFrame) -> pd.DataFrame:
    """Convert Snowflake Decimal columns to float so numpy/pandas ops work."""
    for col in df.columns:
        try:
            if df[col].apply(lambda x: isinstance(x, decimal.Decimal)).any():
                df[col] = df[col].apply(lambda x: float(x) if isinstance(x, decimal.Decimal) else x)
        except Exception:
            pass
    return df


# ---------------------------------------------------------------------------
# Data loading via Snowpark session
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600)
def load_countries():
    df = session.sql(f"SELECT * FROM {current_db}.ANALYTICS.FCT_COUNTRY_INDICATORS").to_pandas()
    df.columns = df.columns.str.lower()
    return _coerce_decimals(df)


@st.cache_data(ttl=3600)
def load_regions():
    df = session.sql(f"SELECT * FROM {current_db}.ANALYTICS.AGG_REGION_DEVELOPMENT").to_pandas()
    df.columns = df.columns.str.lower()
    return _coerce_decimals(df)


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
    try:
        if ts is None or pd.isna(ts):
            return "—"
    except TypeError:
        pass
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
    try:
        if ts is None or pd.isna(ts):
            return "🔴"
    except TypeError:
        pass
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
    results = {}
    for env in ENVS:
        results[env] = {}
        for layer, query in FRESHNESS_QUERIES.items():
            try:
                df = session.sql(query.format(db=env)).to_pandas()
                val = df.iloc[0, 0] if len(df) > 0 else None
                results[env][layer] = val
            except Exception:
                results[env][layer] = None
    return results


# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------

countries = _safe_run(load_countries)
regions = _safe_run(load_regions)

st.title("🌍 Global Development Dashboard")
st.caption(f"Data: World Bank indicators + REST Countries · Snowflake {current_db}.ANALYTICS")


# ---------------------------------------------------------------------------
# Cortex Analyst — Ask the Data
# ---------------------------------------------------------------------------

SEMANTIC_MODEL_FILE = f"@{current_db}.ANALYTICS.CORTEX_STAGE/cortex_semantic_model.yaml"


def call_cortex_analyst(messages: list, semantic_model_file: str) -> dict:
    """Call Cortex Analyst via SiS internal API."""
    response_raw = _snowflake.send_snow_api_request(
        "POST",
        "/api/v2/cortex/analyst/message",
        {},
        {},
        {"messages": messages, "semantic_model_file": semantic_model_file},
        {},
        30000,
    )
    if response_raw.get("status") != 200:
        raise RuntimeError(
            f"Cortex Analyst error {response_raw.get('status')}: "
            f"{response_raw.get('content', '')}"
        )
    return json.loads(response_raw["content"])


def render_analyst_message(content_items: list):
    """Render a Cortex Analyst response content array."""
    for item in content_items:
        if item["type"] == "text":
            st.markdown(item["text"])
        elif item["type"] == "sql":
            sql_stmt = item["statement"]
            with st.expander("View SQL"):
                st.code(sql_stmt, language="sql")
            try:
                result_df = session.sql(sql_stmt).to_pandas()
                st.dataframe(result_df, use_container_width=True, hide_index=True)
                # Auto-chart if ≤2 columns and has numeric data
                numeric_cols = result_df.select_dtypes(include="number").columns.tolist()
                if len(result_df.columns) <= 2 and len(numeric_cols) >= 1:
                    st.bar_chart(result_df.set_index(result_df.columns[0]))
            except Exception as e:
                st.error(f"SQL execution failed: {e}")
                st.code(sql_stmt, language="sql")
        elif item["type"] == "suggestions":
            for suggestion in item.get("suggestions", []):
                if st.button(f"💡 {suggestion}", key=f"sug_{hash(suggestion)}"):
                    submit_cortex_question(suggestion)


def submit_cortex_question(question: str):
    """Append user question, call Cortex Analyst, append response."""
    msgs = st.session_state["cortex_messages"]
    msgs.append({"role": "user", "content": [{"type": "text", "text": question}]})

    try:
        with st.spinner("Thinking…"):
            response = call_cortex_analyst(msgs, SEMANTIC_MODEL_FILE)
        analyst_msg = response.get("message", {})
        msgs.append({"role": "analyst", "content": analyst_msg.get("content", [])})
    except Exception as e:
        st.error(f"Cortex Analyst error: {e}")
        # Remove the failed user message so conversation stays clean
        msgs.pop()

    st.rerun()


# ---------------------------------------------------------------------------
# Metrics tab — data loaders & renderer
# ---------------------------------------------------------------------------

@st.cache_data(ttl=3600)
def load_metric_global_summary():
    df = session.table("METRICS.METRIC_GLOBAL_SUMMARY").to_pandas()
    df.columns = df.columns.str.lower()
    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


@st.cache_data(ttl=3600)
def load_metric_income_distribution():
    df = session.table("METRICS.METRIC_INCOME_DISTRIBUTION").to_pandas()
    df.columns = df.columns.str.lower()
    for col in df.select_dtypes(include="object").columns:
        pass  # keep string columns as-is
    for col in df.columns:
        if col != "gdp_bucket":
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


@st.cache_data(ttl=3600)
def load_metric_regional_benchmarks():
    df = session.table("METRICS.METRIC_REGIONAL_BENCHMARKS").to_pandas()
    df.columns = df.columns.str.lower()
    for col in df.columns:
        if col != "region":
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


@st.cache_data(ttl=3600)
def load_metric_data_coverage():
    df = session.table("METRICS.METRIC_DATA_COVERAGE").to_pandas()
    df.columns = df.columns.str.lower()
    for col in df.columns:
        if col != "indicator_name":
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def render_metrics_tab():
    st.subheader("📈 Metrics")
    st.caption(f"Pre-computed analytics from {current_db}.ANALYTICS.METRICS")

    # 1. Global Summary KPIs
    with st.spinner("Loading metrics…"):
        summary = load_metric_global_summary()

    if len(summary) > 0:
        row = summary.iloc[0]
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Countries", f"{int(row.get('total_countries', 0)):,}")
        k2.metric("Global Avg GDP/Capita", f"${row.get('global_avg_gdp_per_capita', 0):,.0f}")
        k3.metric("Global Avg Life Exp", f"{row.get('global_avg_life_expectancy', 0):.1f} yrs")
        k4.metric("High Income %", f"{row.get('pct_high_income', 0):.1f}%")
    else:
        st.warning("No global summary data available.")

    st.divider()

    # 2. Income Distribution
    st.markdown("#### Income Distribution")
    income_df = load_metric_income_distribution()
    if len(income_df) > 0:
        display_income = income_df.rename(columns={
            "gdp_bucket": "Income Bucket",
            "country_count": "Countries",
            "pct_of_total": "% of Total",
            "avg_life_expectancy": "Avg Life Exp",
            "avg_mortality_rate": "Avg Mortality (U5)",
        })
        st.dataframe(
            display_income.style.format({
                "Countries": "{:,.0f}",
                "% of Total": "{:.1f}%",
                "Avg Life Exp": "{:.1f} yrs",
                "Avg Mortality (U5)": "{:.1f}",
            }),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No income distribution data.")

    st.divider()

    # 3. Regional Benchmarks bar chart
    st.markdown("#### Regional Benchmarks — GDP per Capita")
    benchmarks = load_metric_regional_benchmarks()
    if len(benchmarks) > 0 and "avg_gdp_per_capita" in benchmarks.columns:
        chart_df = benchmarks.dropna(subset=["avg_gdp_per_capita"]).sort_values("avg_gdp_per_capita")
        fig = px.bar(
            chart_df,
            x="avg_gdp_per_capita",
            y="region",
            orientation="h",
            labels={"avg_gdp_per_capita": "Avg GDP/Capita (USD)", "region": ""},
            height=400,
        )
        fig.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No regional benchmark data.")

    st.divider()

    # 4. Data Coverage
    st.markdown("#### Data Coverage")
    coverage = load_metric_data_coverage()
    if len(coverage) > 0:
        display_cov = coverage.rename(columns={
            "indicator_name": "Indicator",
            "countries_with_data": "Countries w/ Data",
            "pct_coverage": "Coverage %",
            "global_avg": "Global Avg",
        })
        st.dataframe(
            display_cov.style.format({
                "Countries w/ Data": "{:,.0f}",
                "Coverage %": "{:.1f}%",
                "Global Avg": "{:,.2f}",
            }),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No data coverage information.")


EXAMPLE_QUESTIONS = [
    "Which country has the highest GDP per capita?",
    "Show me average life expectancy by region",
    "Which regions have the lowest literacy rates?",
    "Compare population density across subregions",
]


def render_cortex_tab():
    """Render the Ask the Data tab."""
    # Initialize conversation state
    if "cortex_messages" not in st.session_state:
        st.session_state["cortex_messages"] = []

    # Sidebar: clear button + example questions
    with st.sidebar:
        st.markdown("---")
        st.markdown("**🤖 Ask the Data**")
        if st.button("🗑 Clear conversation"):
            st.session_state["cortex_messages"] = []
            st.rerun()
        st.markdown("**Try asking:**")
        for q in EXAMPLE_QUESTIONS:
            if st.button(q, key=f"example_{hash(q)}"):
                submit_cortex_question(q)

    # Header
    st.subheader("🤖 Ask the Data")
    st.caption("Multi-turn conversation powered by Cortex Analyst")

    st.divider()

    # Render chat history
    msgs = st.session_state["cortex_messages"]
    if not msgs:
        st.info(
            "Ask a question about the data — Cortex Analyst will write and run SQL for you. "
            "Follow up to drill deeper."
        )
    else:
        for msg in msgs:
            if msg["role"] == "user":
                st.markdown("**You:**")
                for item in msg["content"]:
                    if item.get("type") == "text":
                        st.markdown(f"> {item['text']}")
            else:
                st.markdown("**Analyst:**")
                render_analyst_message(msg["content"])
            st.markdown("---")

    # Chat input — st.text_input + button (st.chat_input can't live inside tabs in SiS)
    input_col, btn_col = st.columns([5, 1])
    with input_col:
        question = st.text_input(
            "Ask a question about the data…",
            key="cortex_input",
            label_visibility="collapsed",
            placeholder="Ask a question about the data…",
        )
    with btn_col:
        submitted = st.button("Ask ➜", use_container_width=True)

    if submitted and question and question.strip():
        submit_cortex_question(question.strip())


# ---------------------------------------------------------------------------
# Tabs
# ---------------------------------------------------------------------------

tab_dashboard, tab_metrics, tab_ask = st.tabs(["📊 Dashboard", "📈 Metrics", "🤖 Ask the Data"])

with tab_ask:
    render_cortex_tab()

with tab_metrics:
    render_metrics_tab()

with tab_dashboard:
  try:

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
            try:
                ts_valid = ts is not None and not pd.isna(ts)
            except TypeError:
                ts_valid = ts is not None

            if ts_valid:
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
        }, na_rep="—"),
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

  except Exception as e:
    st.error(f"Dashboard error: {type(e).__name__}: {e}")
    st.code(_tb.format_exc())
