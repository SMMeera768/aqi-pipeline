"""Step 7 tests. They create a throwaway database, so the real aqi database is never touched.

They need the Docker database running, and a user that may create databases."""

import json
import os
import socket
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

import run_pipeline as rp
from check_db import get_conninfo

PROJECT_SQL = sorted((rp.PROJECT_DIR / "sql").glob("*.sql"))


def make_raw(station="TEST Station 1", pollutant="NO2", **changes):
    raw = {
        "country": "India", "state": "TamilNadu", "city": "Testpur",
        "station": station, "last_update": "27-12-2026 19:00:00",
        "latitude": "10.1", "longitude": "76.1", "pollutant_id": pollutant,
        "min_value": "22", "max_value": "23", "avg_value": "23",
    }

    raw.update(changes)

    return raw


def write_snapshot(folder, name, records, fetched_at="2026-12-27T14:00:00+00:00"):
    path = folder / name
    path.write_text(json.dumps({"fetched_at": fetched_at, "records": records}), encoding="utf-8")
    return path


@contextmanager
def throwaway_database(monkeypatch, sql_files):
    """Create a database, point the settings at it, and always drop it again.

    Skip only if nothing is listening. A wrong password, a missing permission or a
    broken migration must fail."""

    load_dotenv()

    if os.environ["POSTGRES_HOST"] == "localhost":
        # On Windows, "localhost" tries IPv6 first and adds about 2 seconds per connection.
        monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")

    try:
        socket.create_connection((os.environ["POSTGRES_HOST"],
                                  int(os.environ["POSTGRES_PORT"])), timeout=5).close()
    except OSError:
        pytest.skip("PostgreSQL is not running")

    name = f"aqi_test_{uuid.uuid4().hex[:8]}"

    with psycopg.connect(get_conninfo(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))

        try:
            monkeypatch.setenv("POSTGRES_DB", name)

            with psycopg.connect(get_conninfo()) as conn:
                for path in sql_files:
                    conn.execute(path.read_text(encoding="utf-8"))

            yield name
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def test_db(monkeypatch):
    """A fresh database with all migrations applied; dropped afterwards."""

    with throwaway_database(monkeypatch, PROJECT_SQL) as name:
        yield name


def query(statement, *params):
    with psycopg.connect(get_conninfo()) as conn:
        return conn.execute(statement, params).fetchall()


def runs():
    return query(
        "SELECT status, run_mode, source_file, clean_readings, stations, load_counts, "
        "warning, error, finished_at IS NOT NULL FROM pipeline_run ORDER BY run_id"
    )


def test_successful_run_is_recorded(test_db, tmp_path):
    path = write_snapshot(tmp_path, "a.json", [make_raw(), make_raw(pollutant="SO2")])

    rp.run_pipeline(path, "file")

    (status, mode, source, clean, stations, counts, warning, error, finished), = runs()

    assert (status, mode, clean, stations, warning, error, finished) == (
        "succeeded", "file", 2, 1, None, None, True)
    assert counts["readings_inserted"] == 2
    assert source.endswith("a.json")


def test_second_run_of_same_file_changes_nothing(test_db, tmp_path):
    path = write_snapshot(tmp_path, "a.json", [make_raw()])

    rp.run_pipeline(path, "file")
    rp.run_pipeline(path, "file")

    second_counts = runs()[1][5]

    assert second_counts["readings_inserted"] == 0
    assert second_counts["readings_unchanged"] == 1


def test_failed_run_is_recorded_and_raised(test_db, tmp_path):
    path = write_snapshot(tmp_path, "bad.json", [make_raw()], fetched_at="2026-12-27T14:00:00")

    with pytest.raises(ValueError):
        rp.run_pipeline(path, "file")

    (status, *_, error, finished), = runs()

    assert status == "failed"
    assert "no timezone" in error
    assert finished is True


def test_overlapping_run_is_skipped(test_db, tmp_path):
    path = write_snapshot(tmp_path, "a.json", [make_raw()])

    with psycopg.connect(get_conninfo()) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (rp.LOCK_KEY,))
        assert rp.run_pipeline(path, "file") is None
        other.execute("SELECT pg_advisory_unlock(%s)", (rp.LOCK_KEY,))

    (status, *_), = runs()

    assert status == "skipped"


def test_leftover_running_row_is_marked_abandoned(test_db, tmp_path):
    with psycopg.connect(get_conninfo()) as conn:
        conn.execute("INSERT INTO pipeline_run (run_mode, status) VALUES ('scheduled', 'running')")

    rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")

    statuses = [row[0] for row in runs()]

    assert statuses == ["abandoned", "succeeded"]


def test_coverage_drop_gives_a_warning(test_db, tmp_path):
    many = [make_raw(station=f"TEST Station {i}") for i in range(10)]
    rp.run_pipeline(write_snapshot(tmp_path, "a.json", many), "file")

    few = [make_raw(station="TEST Station 0", last_update="27-12-2026 20:00:00")]
    rp.run_pipeline(write_snapshot(tmp_path, "b.json", few, "2026-12-27T15:00:00+00:00"), "file")

    warning = runs()[1][6]

    assert warning == "only 1 stations; the last successful run had 10"


def test_ingest_must_create_exactly_one_snapshot(monkeypatch):
    class Done:
        returncode = 0

    monkeypatch.setattr(rp.subprocess, "run", lambda *args, **kwargs: Done())

    with pytest.raises(RuntimeError, match="expected 1 new snapshot"):
        rp.run_ingest()


# Extra tests: cases the seven tests above do not cover.

FAKE_KEY = "fake-api-key-123"
FAKE_PASSWORD = "fake db password"


def stations(count):
    return [make_raw(station=f"TEST Station {i}") for i in range(count)]


def lock_is_free():
    with psycopg.connect(get_conninfo()) as conn:
        return conn.execute("SELECT pg_try_advisory_lock(%s)", (rp.LOCK_KEY,)).fetchone()[0]


def run_main(monkeypatch, *arguments):
    """Run the command line and return its exit code."""

    monkeypatch.setattr(sys, "argv", ["run_pipeline.py", *map(str, arguments)])

    try:
        rp.main()
    except SystemExit as stop:
        return stop.code

    return 0


# What a run records

def test_all_metadata_is_stored(test_db, tmp_path):
    records = [make_raw(), make_raw(), make_raw(pollutant="SO2"),
               make_raw(station="TEST Station 2"), make_raw(pollutant="XYZ")]
    path = write_snapshot(tmp_path, "a.json", records)

    run_id = rp.run_pipeline(path, "file")

    row, = query("SELECT run_id, fetched_at, raw_records, clean_readings, exact_duplicates, rejected, "
                 "stations, load_counts, finished_at >= started_at FROM pipeline_run")

    assert row == (run_id, datetime(2026, 12, 27, 14, 0, tzinfo=timezone.utc), 5, 3, 1, 1, 2, {
        "stations_new": 2, "stations_updated": 0, "readings_inserted": 3, "readings_updated": 0,
        "readings_confirmed": 0, "readings_unchanged": 0, "rejected": 1}, True)


@pytest.mark.parametrize("arguments, recorded", [
    (["--mode", "scheduled"], "scheduled"),
    ([], "manual"),
    (["--file", "SNAPSHOT", "--mode", "scheduled"], "file"),
])
def test_run_mode_is_recorded(test_db, tmp_path, monkeypatch, arguments, recorded):
    path = write_snapshot(tmp_path, "a.json", [make_raw()])
    monkeypatch.setattr(rp, "run_ingest", lambda: path)

    assert run_main(monkeypatch, *[path if a == "SNAPSHOT" else a for a in arguments]) == 0
    assert runs()[0][:2] == ("succeeded", recorded)


def test_unknown_mode_is_refused(test_db, tmp_path):
    with pytest.raises(psycopg.errors.CheckViolation):
        rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "typo")

    assert runs() == []
    assert lock_is_free()


# Coverage warning

@pytest.mark.parametrize("count, warns", [(8, False), (7, True), (12, False), (0, True)])
def test_warning_starts_below_80_percent(test_db, tmp_path, count, warns):
    rp.run_pipeline(write_snapshot(tmp_path, "a.json", stations(10)), "file")
    rp.run_pipeline(write_snapshot(tmp_path, "b.json", stations(count)), "file")

    first, second = runs()

    assert first[6] is None
    assert second[0] == "succeeded"
    assert (second[6] is not None) == warns


def test_only_successful_runs_are_the_baseline(test_db, tmp_path):
    rp.run_pipeline(write_snapshot(tmp_path, "a.json", stations(10)), "file")

    with psycopg.connect(get_conninfo()) as conn:
        for status in ("failed", "skipped", "abandoned"):
            conn.execute("INSERT INTO pipeline_run (run_mode, status, finished_at, stations) "
                         "VALUES ('file', %s, now(), 1)", (status,))

    rp.run_pipeline(write_snapshot(tmp_path, "b.json", stations(7)), "file")

    assert runs()[-1][6] == "only 7 stations; the last successful run had 10"


def test_a_low_run_becomes_the_next_baseline(test_db, tmp_path):
    """Known limitation: only the first run after a drop warns."""

    for name, count in [("a.json", 10), ("b.json", 5), ("c.json", 5)]:
        rp.run_pipeline(write_snapshot(tmp_path, name, stations(count)), "file")

    assert [row[6] is not None for row in runs()] == [False, True, False]


# Failures

def test_unreadable_snapshots_are_recorded_and_free_the_lock(test_db, tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text('{"fetched_at": ', encoding="utf-8")

    for path, error in [(tmp_path / "missing.json", FileNotFoundError), (broken, json.JSONDecodeError)]:
        with pytest.raises(error):
            rp.run_pipeline(path, "file")

        status, _, source, *_, message, _ = runs()[-1]

        assert status == "failed"
        assert source.endswith(path.name)
        assert error.__name__ in message
        assert lock_is_free()

    rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")
    assert [row[0] for row in runs()] == ["failed", "failed", "succeeded"]


def test_failed_load_is_rolled_back_but_the_run_is_kept(test_db, tmp_path, monkeypatch):
    real = rp.load_snapshot

    def fail_before_commit(conn, *args):
        real(conn, *args)
        assert conn.execute("SELECT COUNT(*) FROM fact_reading").fetchone() == (1,)
        raise RuntimeError("test failure")

    monkeypatch.setattr(rp, "load_snapshot", fail_before_commit)

    with pytest.raises(RuntimeError, match="test failure"):
        rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")

    (status, _, _, clean, _, counts, _, error, finished), = runs()

    assert (status, clean, counts, finished) == ("failed", 1, None, True)
    assert "test failure" in error
    assert query("SELECT (SELECT COUNT(*) FROM fact_reading), (SELECT COUNT(*) FROM dim_station)") == [(0, 0)]
    assert lock_is_free()


def test_counts_are_not_recorded_if_the_commit_fails(test_db, tmp_path, monkeypatch):
    real = rp.load_snapshot

    def lose_connection_before_commit(conn, *args):
        counts = real(conn, *args)
        query("SELECT pg_terminate_backend(%s, 5000)", conn.info.backend_pid)
        return counts

    monkeypatch.setattr(rp, "load_snapshot", lose_connection_before_commit)

    with pytest.raises(psycopg.OperationalError):
        rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")

    (status, *_, counts, _, _, _), = runs()

    assert query("SELECT COUNT(*) FROM fact_reading") == [(0,)]
    assert (status, counts) == ("failed", None)


def test_coverage_check_that_fails_does_not_leave_loaded_data(test_db, tmp_path, monkeypatch):
    def fail(*args):
        raise RuntimeError("test failure")

    monkeypatch.setattr(rp, "coverage_warning", fail)

    with pytest.raises(RuntimeError, match="test failure"):
        rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")

    assert runs()[0][0] == "failed"
    assert query("SELECT COUNT(*) FROM fact_reading") == [(0,)]


def test_failure_to_record_success_says_the_data_was_loaded(test_db, tmp_path, monkeypatch):
    """The data and the run row are committed separately, so this gap cannot be closed."""

    path = write_snapshot(tmp_path, "a.json", [make_raw()])

    with monkeypatch.context() as patch:
        patch.setattr(rp, "finish_run", lambda *args: 1 / 0)

        with pytest.raises(RuntimeError, match="the data was loaded, but"):
            rp.run_pipeline(path, "file")

    assert query("SELECT COUNT(*) FROM fact_reading") == [(1,)]
    assert runs()[0][0] == "running"

    rp.run_pipeline(path, "file")
    assert [row[0] for row in runs()] == ["abandoned", "succeeded"]


# Secrets

def test_secrets_are_never_recorded_or_printed(test_db, tmp_path, monkeypatch, capsys):
    path = write_snapshot(tmp_path, "a.json", [make_raw()])
    monkeypatch.setenv("DATA_GOV_API_KEY", FAKE_KEY)

    # Keep the real connection, but let the settings hold a fake password, so a
    # failing test can never print the real one.
    conninfo = get_conninfo()
    monkeypatch.setattr(rp, "get_conninfo", lambda: conninfo)
    monkeypatch.setitem(globals(), "get_conninfo", lambda: conninfo)
    monkeypatch.setenv("POSTGRES_PASSWORD", FAKE_PASSWORD)

    message = (f"HTTP 500 for https://api.example/x?api-key={FAKE_KEY}&limit=1 then /x?api-key=other-key "
               f"key {FAKE_KEY} password={FAKE_PASSWORD} postgresql://user:other-password@host/db")

    def fail(*args):
        raise RuntimeError(message)

    monkeypatch.setattr(rp, "load_snapshot", fail)

    assert run_main(monkeypatch, "--file", path) == 1

    printed = "".join(capsys.readouterr())
    recorded = runs()[0][7]

    for text in (printed, recorded):
        assert "HTTP 500" in text
        for secret in (FAKE_KEY, "other-key", FAKE_PASSWORD, "other-password"):
            assert secret not in text


def test_password_with_spaces_and_quotes_is_escaped(monkeypatch):
    """Unescaped, psycopg's error repeated part of the password."""

    load_dotenv()

    for password in (FAKE_PASSWORD, "it's\\fake"):
        monkeypatch.setenv("POSTGRES_PASSWORD", password)
        assert conninfo_to_dict(get_conninfo())["password"] == password


# Running ingest.py

@pytest.fixture
def fake_ingest(tmp_path, monkeypatch):
    """A temporary project folder whose src/ingest.py contains the given code."""

    monkeypatch.setattr(rp, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(rp, "RAW_DIR", tmp_path / "data" / "raw")
    (tmp_path / "data" / "raw" / "2026-12-27").mkdir(parents=True)
    (tmp_path / "src").mkdir()

    def write(code):
        (tmp_path / "src" / "ingest.py").write_text(code, encoding="utf-8")

    return write


def save(name):
    text = json.dumps({"fetched_at": "2026-12-27T14:00:00+00:00", "records": [make_raw()]})
    return f"open('data/raw/2026-12-27/{name}', 'w').write({text!r})\n"


def test_one_new_snapshot_is_loaded(test_db, tmp_path, fake_ingest):
    (tmp_path / "data/raw/2026-12-27/aqi_000001.json").write_text("older file", encoding="utf-8")
    fake_ingest(save("aqi_000002.json"))

    rp.run_pipeline()

    status, mode, source, *_ = runs()[0]

    assert (status, mode) == ("succeeded", "manual")
    assert source.endswith("aqi_000002.json")


def test_two_new_snapshots_are_refused(fake_ingest):
    fake_ingest(save("aqi_000001.json") + save("aqi_000002.json"))

    with pytest.raises(RuntimeError, match="found 2"):
        rp.run_ingest()


@pytest.mark.parametrize("code, reason", [
    ("raise RuntimeError('API request failed: HTTP 403')", "API request failed: HTTP 403"),
    ("raise RuntimeError('Gave up after 3 attempts at offset 0: ReadTimeout')", "ReadTimeout"),
    ("raise SystemExit('DATA_GOV_API_KEY is missing from .env')", "DATA_GOV_API_KEY is missing"),
    ("raise SystemExit(3)", "exit code 3"),
])
def test_the_reason_ingest_failed_is_recorded(test_db, fake_ingest, code, reason):
    fake_ingest(code)

    with pytest.raises(RuntimeError):
        rp.run_pipeline()

    assert runs()[0][0] == "failed"
    assert reason in runs()[0][7]


def test_ingest_failure_does_not_reveal_the_key(test_db, fake_ingest, monkeypatch, capsys):
    monkeypatch.setenv("DATA_GOV_API_KEY", FAKE_KEY)
    fake_ingest(f"raise RuntimeError('bad reply from https://api.example/x?api-key={FAKE_KEY}')")

    assert run_main(monkeypatch) == 1
    assert "bad reply" in runs()[0][7]
    assert FAKE_KEY not in runs()[0][7] + "".join(capsys.readouterr())


# The lock

def test_skipped_run_does_nothing_else(test_db, tmp_path, monkeypatch):
    def never(*args):
        raise AssertionError("must not run")

    monkeypatch.setattr(rp, "run_ingest", never)
    monkeypatch.setattr(rp, "load_snapshot", never)

    with psycopg.connect(get_conninfo(), autocommit=True) as active:
        assert rp.start_run(active, "scheduled")
        assert run_main(monkeypatch) == 2
        assert [row[:2] for row in runs()] == [("running", "scheduled"), ("skipped", "manual")]
        assert not lock_is_free()

    assert lock_is_free()


def test_run_whose_connection_died_is_abandoned_by_the_next(test_db, tmp_path):
    with psycopg.connect(get_conninfo(), autocommit=True) as stopped:
        rp.start_run(stopped, "manual")

    assert runs()[0][0] == "running"

    rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")

    first, second = runs()

    assert (first[0], first[7], first[8]) == ("abandoned", "process stopped before finishing", True)
    assert second[0] == "succeeded"


# Exit codes when the database cannot be reached

def test_unreachable_database_exits_with_1(monkeypatch, tmp_path, capsys):
    load_dotenv()

    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))  # reserved but not listening
        monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
        monkeypatch.setenv("POSTGRES_PORT", str(unused.getsockname()[1]))
        assert run_main(monkeypatch, "--file", tmp_path / "a.json") == 1

    assert "OperationalError" in capsys.readouterr().err


# The table and the throwaway database

@pytest.mark.parametrize("mode, status, finished, allowed", [
    ("manual", "running", None, True),
    ("manual", "succeeded", "now", True),
    ("typo", "running", None, False),
    ("manual", "typo", "now", False),
    ("manual", "running", "now", False),
    ("manual", "succeeded", None, False),
])
def test_table_refuses_impossible_rows(test_db, mode, status, finished, allowed):
    with psycopg.connect(get_conninfo()) as conn:
        def insert():
            conn.execute("INSERT INTO pipeline_run (run_mode, status, finished_at) "
                         "VALUES (%s, %s, %s::timestamptz)", (mode, status, finished))

        if allowed:
            insert()
        else:
            with pytest.raises(psycopg.errors.CheckViolation):
                insert()


def test_migrations_can_run_again_without_losing_anything(test_db, tmp_path):
    rp.run_pipeline(write_snapshot(tmp_path, "a.json", [make_raw()]), "file")
    everything = "SELECT (SELECT COUNT(*) FROM dim_pollutant), (SELECT COUNT(*) FROM fact_reading), " \
                 "(SELECT COUNT(*) FROM pipeline_run)"
    before = query(everything)

    with psycopg.connect(get_conninfo()) as conn:
        for path in PROJECT_SQL:
            conn.execute(path.read_text(encoding="utf-8"))

    assert query(everything) == before == [(7, 1, 1)]


def test_throwaway_database_is_dropped_when_a_migration_fails(monkeypatch, tmp_path):
    broken = tmp_path / "broken.sql"
    broken.write_text("SELECT nothing_like_this", encoding="utf-8")

    with throwaway_database(monkeypatch, []) as outer:
        with pytest.raises(psycopg.errors.UndefinedColumn):
            with throwaway_database(monkeypatch, [broken]):
                pass

        # The setting still names the database that was dropped.
        dropped = os.environ["POSTGRES_DB"]
        monkeypatch.setenv("POSTGRES_DB", outer)
        remaining = [name for (name,) in query("SELECT datname FROM pg_database")]

        assert dropped.startswith("aqi_test_") and dropped != outer
        assert outer in remaining
        assert dropped not in remaining
