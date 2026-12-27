"""Step 5 tests. They need the Docker database running, with apply_schema.py
already run.
Every test rolls back, so nothing is left in the database."""

import json
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

from check_db import get_conninfo
import load as load_module
from load import load_snapshot, read_snapshot
from transform import transform_snapshot


FETCHED = datetime(2026, 12, 27, 14, 0, tzinfo=timezone.utc)

LATER = datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc)

EARLIER = datetime(2026, 12, 27, 13, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def database():
    """One connection shared by all tests, because connecting takes about 2 seconds.

    Skip only if nothing is listening. A wrong password or database name must fail."""

    load_dotenv()

    try:
        socket.create_connection((os.environ["POSTGRES_HOST"],
                                  int(os.environ["POSTGRES_PORT"])), timeout=5).close()
    except OSError:
        pytest.skip("PostgreSQL is not running")

    connection = psycopg.connect(get_conninfo())

    yield connection

    connection.close()


@pytest.fixture
def conn(database):
    yield database

    database.rollback()


def make_raw(**changes):
    raw = {
        "country": "India", "state": "TamilNadu", "city": "Testpur",
        "station": "TEST Station 1", "last_update": "27-12-2026 19:00:00",
        "latitude": "10.1234567", "longitude": "76.1", "pollutant_id": "NO2",
        "min_value": "22", "max_value": "23", "avg_value": "23",
    }

    raw.update(changes)

    return raw


def load(conn, records, fetched_at=FETCHED, source="test.json"):
    clean, rejected, _ = transform_snapshot(records, source)

    return load_snapshot(conn, clean, rejected, source, fetched_at)


def test_first_load_inserts_and_second_load_changes_nothing(conn):
    records = [
        make_raw(),
        make_raw(pollutant_id="SO2", min_value="10",
                 max_value="12", avg_value="11")
    ]

    first = load(conn, records)
    second = load(conn, records)

    assert first["stations_new"] == 1
    assert first["readings_inserted"] == 2
    assert second["readings_inserted"] == 0
    assert second["readings_updated"] == 0
    assert second["readings_unchanged"] == 2


def test_na_is_stored_as_null(conn):
    load(conn, [make_raw(min_value="NA", max_value="NA", avg_value="NA")])

    row = conn.execute(
        "SELECT f.avg_value FROM fact_reading f JOIN dim_station d USING (station_id) "
        "WHERE d.station_name = 'TEST Station 1'"
    ).fetchone()

    assert row == (None,)


def test_newer_fetch_updates_a_changed_value(conn):
    load(conn, [make_raw()])

    counts = load(conn, [make_raw(avg_value="22")],
                  fetched_at=LATER, source="later.json")

    assert counts["readings_updated"] == 1

    value, source = conn.execute(
        "SELECT f.avg_value, f.source_file FROM fact_reading f JOIN dim_station d USING (station_id) "
        "WHERE d.station_name = 'TEST Station 1'"
    ).fetchone()

    assert value == 22
    assert source == "later.json"


def test_older_fetch_never_overwrites_newer_data(conn):
    load(conn, [make_raw()])

    counts = load(conn, [make_raw(avg_value="22")],
                  fetched_at=EARLIER, source="older.json")

    assert counts["readings_updated"] == 0
    assert counts["readings_unchanged"] == 1


def test_rejected_records_are_replaced_not_duplicated(conn):
    records = [make_raw(), make_raw(pollutant_id="XYZ")]

    load(conn, records, source="rej.json")
    load(conn, records, source="rej.json")

    count = conn.execute(
        "SELECT COUNT(*) FROM rejected_reading WHERE source_file = 'rej.json'"
    ).fetchone()[0]

    assert count == 1


def test_coordinates_are_rounded_once_so_reloads_match(conn):
    load(conn, [make_raw()])

    second = load(conn, [make_raw()], fetched_at=FETCHED)

    assert second["stations_updated"] == 0

    lat = conn.execute(
        "SELECT latitude FROM dim_station WHERE station_name = 'TEST Station 1'"
    ).fetchone()[0]

    assert str(lat) == "10.123457"


def test_station_with_conflicting_details_is_not_loaded(conn):
    records = [
        make_raw(),
        make_raw(pollutant_id="SO2", city="Elsewhere")
    ]

    with pytest.raises(ValueError, match="conflicting details"):
        load(conn, records)


# Extra tests: load rules and edge cases the tests above do not cover.

def stored(conn):
    """The one TEST reading as (min, max, avg, source_file, fetched_at)."""

    (row,) = conn.execute(
        "SELECT f.min_value, f.max_value, f.avg_value, f.source_file, f.fetched_at "
        "FROM fact_reading f JOIN dim_station d USING (station_id) "
        "WHERE d.station_name = 'TEST Station 1'"
    ).fetchall()

    return row


def station(conn):
    return conn.execute(
        "SELECT station_id, city, last_seen_at FROM dim_station "
        "WHERE station_name = 'TEST Station 1'"
    ).fetchone()


NO_VALUES = {"min_value": "NA", "max_value": "NA", "avg_value": "NA"}


# Which fetch wins

def test_unchanged_newer_fetch_protects_the_value_from_a_fetch_in_between(conn):
    load(conn, [make_raw()], fetched_at=FETCHED, source="1400.json")
    load(conn, [make_raw()], fetched_at=FETCHED + timedelta(hours=2), source="1600.json")
    load(conn, [make_raw(avg_value="22")], fetched_at=LATER, source="1500.json")

    assert stored(conn)[2] == 23


def test_newer_fetch_with_same_values_is_confirmed_not_updated(conn):
    load(conn, [make_raw()])
    conn.execute("UPDATE fact_reading SET loaded_at = '2000-01-01Z' WHERE source_file = 'test.json'")

    first = load(conn, [make_raw()], fetched_at=LATER, source="later.json")
    again = load(conn, [make_raw()], fetched_at=LATER, source="later.json")

    assert (first["readings_updated"], first["readings_confirmed"]) == (0, 1)
    assert (again["readings_confirmed"], again["readings_unchanged"]) == (0, 1)
    assert stored(conn)[3:] == ("later.json", LATER)

    # loaded_at still says when the values themselves were last written.
    loaded_at = conn.execute(
        "SELECT loaded_at FROM fact_reading WHERE source_file = 'later.json'"
    ).fetchone()[0]
    assert loaded_at.year == 2000


def test_equal_fetch_times_let_the_last_load_win(conn):
    """Current policy, so that a file can be reloaded after a cleaning rule is fixed."""

    load(conn, [make_raw()], source="a.json")
    load(conn, [make_raw(avg_value="22")], source="b.json")
    assert stored(conn)[2:4] == (22, "b.json")

    load(conn, [make_raw()], source="a.json")
    assert stored(conn)[2:4] == (23, "a.json")


@pytest.mark.parametrize("before, after, new_avg", [
    (NO_VALUES, {}, 23),
    ({}, NO_VALUES, None),
])
def test_only_a_newer_fetch_can_change_to_or_from_null(conn, before, after, new_avg):
    load(conn, [make_raw(**before)])
    original = stored(conn)

    load(conn, [make_raw(**after)], fetched_at=EARLIER)
    assert stored(conn) == original

    counts = load(conn, [make_raw(**after)], fetched_at=LATER)
    assert counts["readings_updated"] == 1
    assert stored(conn)[2] == new_avg


# Stations

def test_station_details_follow_the_newest_fetch(conn):
    load(conn, [make_raw()])
    station_id = station(conn)[0]

    older = load(conn, [make_raw(city="Oldtown")], fetched_at=EARLIER)
    assert older["stations_updated"] == 0
    assert station(conn) == (station_id, "Testpur", FETCHED)

    newer = load(conn, [make_raw(city="Newtown")], fetched_at=LATER)
    assert newer["stations_updated"] == 1
    assert station(conn) == (station_id, "Newtown", LATER)


def test_stations_updated_includes_a_new_last_seen_at_alone(conn):
    load(conn, [make_raw()])

    assert load(conn, [make_raw()], fetched_at=LATER)["stations_updated"] == 1
    assert load(conn, [make_raw()], fetched_at=LATER)["stations_updated"] == 0


# Values

def test_reload_with_all_optional_values_missing_changes_nothing(conn):
    records = [make_raw(**NO_VALUES, latitude="NA", longitude="NA")]
    load(conn, records)
    second = load(conn, records)

    assert second["stations_updated"] == 0
    assert second["readings_unchanged"] == 1


def test_zero_rounding_and_largest_value(conn):
    records = [make_raw(min_value="0", avg_value="22.005", max_value="99999999.99")]
    load(conn, records)

    assert [str(v) for v in stored(conn)[:3]] == ["0.00", "99999999.99", "22.01"]
    assert load(conn, records)["readings_unchanged"] == 1


# Rejected records and unusual snapshots

def test_rejections_are_stored_with_lineage_and_removed_once_fixed(conn):
    bad = make_raw(pollutant_id="XYZ")
    counts = load(conn, [make_raw(), bad], source="rej.json")
    query = "SELECT raw_record, reason FROM rejected_reading WHERE source_file = 'rej.json'"

    assert (counts["readings_inserted"], counts["rejected"]) == (1, 1)
    assert conn.execute(query).fetchall() == [(bad, "unknown pollutant: XYZ")]

    load(conn, [make_raw()], source="rej.json")
    assert conn.execute(query).fetchall() == []


@pytest.mark.parametrize("records, rejected", [([], 0), ([make_raw(pollutant_id="XYZ")], 1)])
def test_snapshot_without_clean_readings(conn, records, rejected):
    counts = load(conn, records)

    assert counts.pop("rejected") == rejected
    assert set(counts.values()) == {0}


def test_pollutant_missing_from_the_database_stops_the_load(conn):
    conn.execute("UPDATE dim_pollutant SET code = 'TEST' WHERE code = 'NO2'")

    with pytest.raises(ValueError, match="pollutants missing.*NO2"):
        load(conn, [make_raw()])


# Transactions and schema

def test_error_after_all_writes_rolls_everything_back(conn):
    count = ("SELECT (SELECT COUNT(*) FROM dim_station WHERE station_name = 'TEST Station 1'), "
             "(SELECT COUNT(*) FROM fact_reading WHERE source_file = 'rollback.json'), "
             "(SELECT COUNT(*) FROM rejected_reading WHERE source_file = 'rollback.json')")

    with pytest.raises(RuntimeError, match="test"):
        with psycopg.connect(get_conninfo()) as other:
            load(other, [make_raw(), make_raw(pollutant_id="XYZ")], source="rollback.json")
            assert other.execute(count).fetchone() == (1, 1, 1)
            raise RuntimeError("test")

    assert conn.execute(count).fetchone() == (0, 0, 0)


def test_staging_table_is_dropped(conn):
    load(conn, [make_raw()])

    assert conn.execute("SELECT to_regclass('pg_temp.stage_reading')").fetchone() == (None,)


def test_sql_files_can_be_run_again(conn):
    query = "SELECT code, unit FROM dim_pollutant ORDER BY pollutant_id"
    before = conn.execute(query).fetchall()

    for path in sorted(Path("sql").glob("*.sql")):
        conn.execute(path.read_text(encoding="utf-8"))

    assert conn.execute(query).fetchall() == before
    assert len(before) == 7


# Reading the file (no database needed)

def snapshot_file(folder, **data):
    path = folder / "snapshot.json"
    path.write_text(json.dumps({"records": [], **data}), encoding="utf-8")
    return path


@pytest.mark.parametrize("text", ["2026-12-27T14:00:00+00:00", "2026-12-27T14:00:00Z",
                                  "2026-12-27T19:30:00+05:30"])
def test_fetched_at_with_a_timezone_is_accepted(tmp_path, text):
    assert read_snapshot(snapshot_file(tmp_path, fetched_at=text)) == ([], FETCHED)


@pytest.mark.parametrize("data, error", [
    ({"fetched_at": "2026-12-27T14:00:00"}, ValueError),
    ({"fetched_at": "yesterday"}, ValueError),
    ({}, KeyError),
])
def test_unclear_fetched_at_is_refused(tmp_path, data, error):
    with pytest.raises(error):
        read_snapshot(snapshot_file(tmp_path, **data))


def test_source_name_is_the_same_however_the_path_is_typed():
    name = "data/raw/2026-12-27/aqi_140401.json"
    root = Path(load_module.__file__).resolve().parents[1]

    assert load_module.source_name(root / name) == name
    assert load_module.source_name(root / "src" / ".." / name) == name
    assert load_module.source_name(Path(os.path.relpath(root / name))) == name
