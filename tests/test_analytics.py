"""Step 8 tests. Each test builds a throwaway database, loads a few readings and checks the views.

They need the Docker database running."""

from datetime import date, datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from check_db import get_conninfo
from load import PROJECT_DIR, load_snapshot
from refresh_views import refresh_all
from test_run_pipeline import PROJECT_SQL, throwaway_database
from transform import transform_snapshot

FETCHED = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    """A connection to a fresh database with all migrations applied; dropped afterwards."""

    with throwaway_database(monkeypatch, PROJECT_SQL):
        with psycopg.connect(get_conninfo(), autocommit=True) as conn:
            yield conn


def raw(station="TEST A", city="Testpur", pollutant="NO2", when="27-12-2026 19:00:00", avg="23"):
    low = "NA" if avg == "NA" else str(int(avg) - 1)
    high = "NA" if avg == "NA" else str(int(avg) + 1)

    return {
        "country": "India", "state": "TamilNadu", "city": city, "station": station,
        "last_update": when, "latitude": "10.1", "longitude": "76.1", "pollutant_id": pollutant,
        "min_value": low, "max_value": high, "avg_value": avg,
    }


def load(conn, records, fetched_at=FETCHED, source="test.json"):
    clean, rejected, _ = transform_snapshot(records, source)

    with conn.transaction():
        load_snapshot(conn, clean, rejected, source, fetched_at)


def test_latest_view_keeps_only_the_newest_hour(db):
    load(db, [raw(when="27-12-2026 18:00:00", avg="10"), raw(when="27-12-2026 19:00:00", avg="20")])

    rows = db.execute("SELECT avg_value FROM v_latest_reading").fetchall()

    assert rows == [(Decimal("20.00"),)]


def test_city_mean_ignores_na_but_counts_it(db):
    load(db, [raw(station="TEST A", avg="10"), raw(station="TEST B", avg="30"),
              raw(station="TEST C", avg="NA")])

    readings, with_value, mean = db.execute(
        "SELECT readings, readings_with_value, mean_avg_value FROM v_city_hourly"
    ).fetchone()

    assert (readings, with_value, mean) == (3, 2, Decimal("20.00"))


def test_hourly_quality_reports_missing_share(db):
    load(db, [raw(station="TEST A"), raw(station="TEST B", avg="NA"),
              raw(station="TEST C"), raw(station="TEST D")])

    stations, missing, pct = db.execute(
        "SELECT stations, readings_missing, pct_missing FROM v_hourly_quality"
    ).fetchone()

    assert (stations, missing, pct) == (4, 1, Decimal("25.0"))


def test_daily_view_uses_the_indian_calendar_day(db):
    # 01:00 IST on 28 Dec is still 27 Dec in UTC; the daily view must say 28 Dec.
    load(db, [raw(when="28-12-2026 01:00:00", avg="15")])
    refresh_all(db)

    day, hours = db.execute("SELECT day_ist, hours_reported FROM mv_station_daily").fetchone()

    assert (day, hours) == (date(2026, 12, 28), 1)


def test_daily_view_changes_only_after_refresh(db):
    load(db, [raw(when="27-12-2026 18:00:00")])
    refresh_all(db)
    load(db, [raw(when="27-12-2026 19:00:00")], source="later.json")

    before = db.execute("SELECT hours_reported FROM mv_station_daily").fetchone()[0]
    counts = refresh_all(db)
    after = db.execute("SELECT hours_reported FROM mv_station_daily").fetchone()[0]

    assert (before, after) == (1, 2)
    assert counts == {"mv_station_daily": 1}


def test_views_survive_running_the_migrations_again(db):
    load(db, [raw()])

    for path in PROJECT_SQL:
        db.execute(path.read_text(encoding="utf-8"))

    assert db.execute("SELECT COUNT(*) FROM v_reading").fetchone()[0] == 1


# Extra tests

def test_latest_view_shows_na_instead_of_an_older_value(db):
    load(db, [raw(when="27-12-2026 18:00:00", avg="10"), raw(when="27-12-2026 19:00:00", avg="NA")])

    assert db.execute("SELECT avg_value, has_value FROM v_latest_reading").fetchall() == [(None, False)]


def test_all_analysis_queries_run_without_changing_data(db):
    load(db, [raw(city="Coimbatore", pollutant=p, when=w)
              for p in ("PM2.5", "PM10") for w in ("27-12-2026 18:00:00", "27-12-2026 19:00:00")])
    refresh_all(db)
    db.execute("SET default_transaction_read_only = on")  # any write now fails

    result = db.execute((PROJECT_DIR / "queries" / "analytics.sql").read_text(encoding="utf-8"))
    row_counts = [result.rowcount]

    while result.nextset():
        row_counts.append(result.rowcount)

    # Query 4 is empty here: it needs at least 20 readings per state.
    assert row_counts == [1, 1, 4, 0, 2, 2, 2]
