"""
Providence TA Insights — Streamlit in Snowflake
================================================
Forecast explorer with Cortex next-best-action recommendations.
Deployed to ANALYTICS.PROVIDENCE_TA_POC.TA_INSIGHTS.
"""

import streamlit as st
import altair as alt
import pandas as pd
from decimal import Decimal
from snowflake.snowpark.context import get_active_session

st.set_page_config(page_title="Providence TA Insights", layout="wide")

# ── Session ──────────────────────────────────────────────────────────────

session = get_active_session()


def to_float(val):
    """Coerce Snowflake Decimal → float."""
    if isinstance(val, Decimal):
        return float(val)
    return val


@st.cache_data(ttl=300)
def load_forecast() -> pd.DataFrame:
    df = session.sql("""
        SELECT
            FORECAST_MONTH::DATE AS FORECAST_MONTH,
            ROLE_FAMILY::VARCHAR AS ROLE_FAMILY,
            REGION,
            PREDICTED_AVG_TTF, TTF_LOWER_90, TTF_UPPER_90,
            PREDICTED_VOLUME, VOLUME_LOWER_90, VOLUME_UPPER_90,
            PREDICTED_AVG_COST, COST_LOWER_90, COST_UPPER_90
        FROM ANALYTICS.PROVIDENCE_TA_POC.V_2026_FORECAST
        ORDER BY FORECAST_MONTH, ROLE_FAMILY, REGION
    """).to_pandas()
    for col in df.select_dtypes(include=["object"]).columns:
        df[col] = df[col].apply(to_float)
    num_cols = [c for c in df.columns if c not in ("FORECAST_MONTH", "ROLE_FAMILY", "REGION")]
    for c in num_cols:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


@st.cache_data(ttl=300)
def load_anomalies() -> pd.DataFrame:
    df = session.sql("""
        SELECT
            SERIES::VARCHAR AS ROLE_FAMILY,
            TS::DATE AS ANOMALY_MONTH,
            Y AS ACTUAL_COST,
            IS_ANOMALY,
            PERCENTILE,
            DISTANCE
        FROM ANALYTICS.PROVIDENCE_TA_POC.T_COST_ANOMALIES
        WHERE IS_ANOMALY = TRUE
    """).to_pandas()
    for c in ("ACTUAL_COST", "PERCENTILE", "DISTANCE"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


@st.cache_data(ttl=600)
def load_nba() -> pd.DataFrame:
    return session.sql("""
        SELECT ROLE_FAMILY, REGION, FORECAST_MONTH::DATE AS FORECAST_MONTH, RECOMMENDATIONS
        FROM ANALYTICS.PROVIDENCE_TA_POC.T_NBA_RECOMMENDATIONS
    """).to_pandas()


# ── Sidebar filters ─────────────────────────────────────────────────────

st.sidebar.title("🏥 Providence TA")
st.sidebar.markdown("---")

forecast = load_forecast()
anomalies = load_anomalies()
nba = load_nba()

regions = sorted(forecast["REGION"].unique())
roles = sorted(forecast["ROLE_FAMILY"].unique())
months = sorted(forecast["FORECAST_MONTH"].unique())

sel_regions = st.sidebar.multiselect("Region", regions, default=regions)
sel_roles = st.sidebar.multiselect("Role Family", roles, default=roles)

month_labels = [m.strftime("%Y-%m") if hasattr(m, "strftime") else str(m) for m in months]
sel_month_idx = st.sidebar.select_slider(
    "Forecast Month",
    options=list(range(len(months))),
    value=(0, len(months) - 1),
    format_func=lambda i: month_labels[i],
)
sel_months = months[sel_month_idx[0]: sel_month_idx[1] + 1]

# ── Filter data ──────────────────────────────────────────────────────────

mask = (
    forecast["REGION"].isin(sel_regions)
    & forecast["ROLE_FAMILY"].isin(sel_roles)
    & forecast["FORECAST_MONTH"].isin(sel_months)
)
df = forecast[mask].copy()

# ── Header ───────────────────────────────────────────────────────────────

st.title("📊 Providence TA Workforce Insights")
st.caption("2026 Forecast Explorer with Cortex AI Next-Best-Action Recommendations")

if df.empty:
    st.warning("No data for selected filters.")
    st.stop()

# ── KPI Cards ────────────────────────────────────────────────────────────

k1, k2, k3, k4 = st.columns(4)
k1.metric("Avg Time-to-Fill", f"{df['PREDICTED_AVG_TTF'].mean():.1f} days")
k2.metric("Total Predicted Volume", f"{df['PREDICTED_VOLUME'].sum():,.0f}")
k3.metric("Avg Cost/Hire", f"${df['PREDICTED_AVG_COST'].mean():,.0f}")
k4.metric("Anomalies Flagged", f"{len(anomalies[anomalies['ROLE_FAMILY'].isin(sel_roles)])}")

st.markdown("---")

# ── Charts ───────────────────────────────────────────────────────────────

col_chart, col_table = st.columns([1, 1])

with col_chart:
    st.subheader("Predicted Volume by Role Family")
    vol_by_role = df.groupby("ROLE_FAMILY", as_index=False)["PREDICTED_VOLUME"].sum()
    chart = (
        alt.Chart(vol_by_role)
        .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
        .encode(
            x=alt.X("ROLE_FAMILY:N", sort="-y", title="Role Family"),
            y=alt.Y("PREDICTED_VOLUME:Q", title="Total Predicted Volume"),
            color=alt.Color("ROLE_FAMILY:N", legend=None),
            tooltip=["ROLE_FAMILY", alt.Tooltip("PREDICTED_VOLUME:Q", format=",.0f")],
        )
        .properties(height=350)
    )
    st.altair_chart(chart, use_container_width=True)

with col_table:
    st.subheader("Forecast Detail")
    display_df = df[
        ["FORECAST_MONTH", "ROLE_FAMILY", "REGION",
         "PREDICTED_AVG_TTF", "PREDICTED_VOLUME", "PREDICTED_AVG_COST",
         "TTF_LOWER_90", "TTF_UPPER_90", "COST_LOWER_90", "COST_UPPER_90"]
    ].copy()
    display_df.columns = [
        "Month", "Role", "Region", "TTF (days)", "Volume", "Cost/Hire",
        "TTF Low 90%", "TTF High 90%", "Cost Low 90%", "Cost High 90%"
    ]
    st.dataframe(display_df, use_container_width=True, height=350)

st.markdown("---")

# ── Anomaly Callouts ─────────────────────────────────────────────────────

st.subheader("🚨 Cost Anomalies")

anom_filtered = anomalies[anomalies["ROLE_FAMILY"].isin(sel_roles)]
if anom_filtered.empty:
    st.success("No cost anomalies detected for selected role families.")
else:
    for _, row in anom_filtered.iterrows():
        role = row["ROLE_FAMILY"]
        month = row["ANOMALY_MONTH"]
        month_str = month.strftime("%Y-%m") if hasattr(month, "strftime") else str(month)

        # Find matching NBA recommendation
        nba_match = nba[
            (nba["ROLE_FAMILY"] == role)
            & (nba["FORECAST_MONTH"] == month)
        ]
        rec_text = nba_match.iloc[0]["RECOMMENDATIONS"] if not nba_match.empty else "No recommendation available."

        st.error(
            f"**{role}** — {month_str}  \n"
            f"Actual Cost: **${row['ACTUAL_COST']:,.0f}** · "
            f"Percentile: **{row['PERCENTILE']:.1%}** · "
            f"Distance: **{row['DISTANCE']:.2f}σ**"
        )
        with st.expander(f"💡 AI Recommendation for {role} ({month_str})"):
            st.markdown(rec_text)

st.markdown("---")

# ── NBA Panel ────────────────────────────────────────────────────────────

st.subheader("🤖 Cortex Next-Best-Action Recommendations")

nba_col1, nba_col2 = st.columns(2)
with nba_col1:
    nba_role = st.selectbox("Role Family", sel_roles, key="nba_role")
with nba_col2:
    nba_region = st.selectbox("Region", sel_regions, key="nba_region")

nba_filtered = nba[
    (nba["ROLE_FAMILY"] == nba_role)
    & (nba["REGION"] == nba_region)
    & (nba["FORECAST_MONTH"].isin(sel_months))
].sort_values("FORECAST_MONTH")

if nba_filtered.empty:
    st.info("No recommendations available for this selection.")
else:
    for _, row in nba_filtered.iterrows():
        month_str = row["FORECAST_MONTH"].strftime("%Y-%m") if hasattr(row["FORECAST_MONTH"], "strftime") else str(row["FORECAST_MONTH"])
        with st.expander(f"📅 {month_str}", expanded=(len(nba_filtered) <= 3)):
            st.markdown(row["RECOMMENDATIONS"])

st.markdown("---")
st.caption("Powered by Snowflake Cortex AI · Data from Providence TA POC")
