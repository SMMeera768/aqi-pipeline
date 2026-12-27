"""Step 12: dashboard for the AQI pipeline.

Run it from the project folder:  streamlit run src/dashboard.py
"""
import streamlit as st
from dotenv import load_dotenv

import dashboard_data as data

DEFAULT_CITY = "Coimbatore"
DEFAULT_POLLUTANT = "NO2"  # Coimbatore's station has no PM2.5, PM10 or CO values so far

load_dotenv()
st.set_page_config(page_title="India air quality pipeline", layout="wide")


@st.cache_data(ttl=300)
def cached(name: str, *args):
    """Run a dashboard_data query at most once every 5 minutes."""
    return getattr(data, name)(*args)


def pick(options: list[str], preferred: str) -> int:
    return options.index(preferred) if preferred in options else 0


st.title("India air quality pipeline")
st.caption(
    "Hourly readings from data.gov.in (CPCB), cleaned and loaded by this pipeline. "
    "Values keep the source's units, which are not yet verified: compare them with each other, "
    "but don't read them as concentrations or AQI categories. Times are in IST."
)

fresh = cached("freshness")
if fresh.empty:
    st.warning("No readings loaded yet. Run `python src/run_pipeline.py` first.")
    st.stop()

latest = fresh.iloc[0]
runs = cached("last_runs")
col1, col2, col3, col4 = st.columns(4)
col1.metric("Latest hour (IST)", latest["hour_ist"].strftime("%d %b %Y, %H:%M"))
col2.metric("Stations reporting", int(latest["stations"]))
col3.metric("Readings missing (NA)", f"{latest['pct_missing']:.1f}%")
col4.metric("Last pipeline run", runs.iloc[0]["status"] if not runs.empty else "none recorded")

city_options = cached("cities")
pollutant_options = cached("pollutants")
left, right = st.columns([1, 3])
with left:
    city = st.selectbox("City", city_options, index=pick(city_options, DEFAULT_CITY))
    pollutant = st.selectbox(
        "Pollutant", pollutant_options, index=pick(pollutant_options, DEFAULT_POLLUTANT))
with right:
    st.subheader(f"{pollutant} in {city}, by hour")
    trend = cached("city_trend", city, pollutant)
    if trend["mean_value"].notna().any():
        st.line_chart(trend, x="hour_ist", y="mean_value")
        st.caption("Mean of the city's stations. NA readings are left out of the mean.")
    else:
        st.info(f"No {pollutant} values for {city} in the loaded data: every reading was NA.")

st.subheader(f"Highest {pollutant} values in the latest hour")
st.dataframe(cached("top_stations", pollutant), hide_index=True, width="stretch")

st.subheader("Data quality by hour")
quality = cached("hourly_quality")
st.bar_chart(quality, x="hour_ist", y="stations")
st.dataframe(quality, hide_index=True, width="stretch")

st.subheader("Recent pipeline runs")
st.dataframe(runs, hide_index=True, width="stretch")
