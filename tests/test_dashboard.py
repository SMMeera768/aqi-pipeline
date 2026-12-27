"""Step 12 tests. The dashboard runs headless (no browser) against a throwaway database.

They need the Docker database running."""

from datetime import datetime, timezone

import psycopg
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import dashboard_data as data
from check_db import get_conninfo
from load import PROJECT_DIR, load_snapshot
from test_run_pipeline import PROJECT_SQL, throwaway_database
from transform import transform_snapshot

APP = str(PROJECT_DIR / "src" / "dashboard.py")
FETCHED = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    with throwaway_database(monkeypatch, PROJECT_SQL):
        st.cache_data.clear()
        yield
        st.cache_data.clear()


def raw(station, city, pollutant, avg, when="27-12-2026 19:00:00"):
    low = "NA" if avg == "NA" else str(int(avg) - 1)
    high = "NA" if avg == "NA" else str(int(avg) + 1)
    return {
        "country": "India", "state": "TamilNadu", "city": city, "station": station,
        "last_update": when, "latitude": "10.1", "longitude": "76.1", "pollutant_id": pollutant,
        "min_value": low, "max_value": high, "avg_value": avg,
    }


def load(records):
    clean, rejected, _ = transform_snapshot(records, "test.json")
    with psycopg.connect(get_conninfo()) as conn:
        load_snapshot(conn, clean, rejected, "test.json", FETCHED)


def run_app():
    app = AppTest.from_file(APP).run(timeout=30)
    assert not app.exception
    return app


def test_empty_database_shows_a_hint(db):
    app = run_app()

    assert "No readings loaded yet" in app.warning[0].value


def test_headline_numbers_come_from_the_latest_hour(db):
    load([raw("TEST A", "Coimbatore", "NO2", "20"), raw("TEST B", "Coimbatore", "NO2", "NA"),
          raw("TEST C", "Testpur", "NO2", "40"), raw("TEST D", "Testpur", "NO2", "30")])

    metrics = {metric.label: metric.value for metric in run_app().metric}

    assert metrics["Latest hour (IST)"] == "27 Dec 2026, 19:00"
    assert metrics["Stations reporting"] == "4"
    assert metrics["Readings missing (NA)"] == "25.0%"


def test_city_with_only_na_says_so_instead_of_an_empty_chart(db):
    load([raw("TEST A", "Coimbatore", "NO2", "NA"), raw("TEST B", "Testpur", "NO2", "30")])

    app = run_app()

    assert "No NO2 values for Coimbatore" in app.info[0].value


def test_top_stations_are_highest_first_and_skip_na(db):
    load([raw("TEST A", "Testpur", "PM2.5", "50"), raw("TEST B", "Testpur", "PM2.5", "NA"),
          raw("TEST C", "Testpur", "PM2.5", "90")])

    top = data.top_stations("PM2.5")

    assert top["station_name"].tolist() == ["TEST C", "TEST A"]


def test_changing_the_city_and_pollutant_updates_the_page(db):
    load([raw("TEST A", "Coimbatore", "NO2", "20"), raw("TEST C", "Testpur", "SO2", "40")])

    app = run_app()
    app.selectbox[0].set_value("Testpur")
    app.selectbox[1].set_value("SO2")
    app.run(timeout=30)

    assert not app.exception
    assert app.subheader[0].value == "SO2 in Testpur, by hour"
    assert not app.info


def test_dashboard_connection_cannot_change_data(db):
    with data.connect() as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("DELETE FROM dim_pollutant")
