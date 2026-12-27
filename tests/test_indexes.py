"""Step 9 tests. Plan checks run in a throwaway database; nothing touches aqi or aqi_bench.

They need the Docker database running."""

import psycopg
import pytest

from benchmark import QUERIES, plan_nodes
from check_db import get_conninfo
from make_bench_db import fill_sql
from test_run_pipeline import PROJECT_SQL, throwaway_database


@pytest.fixture
def db(monkeypatch):
    """A connection to a fresh database with all migrations applied; dropped afterwards."""

    with throwaway_database(monkeypatch, PROJECT_SQL):
        with psycopg.connect(get_conninfo(), autocommit=True) as conn:
            yield conn


def scans_without_seq_scan(conn, sql):
    """The plan PostgreSQL picks when full-table scans are discouraged: shows an index can be used."""

    conn.execute("SET enable_seqscan = off")
    plan = conn.execute("EXPLAIN (FORMAT JSON) " + sql).fetchone()[0][0]["Plan"]
    return plan_nodes(plan)


def test_plan_nodes_flattens_nested_plans():
    plan = {"Node Type": "Hash Join", "Plans": [
        {"Node Type": "Seq Scan", "Relation Name": "dim_station"},
        {"Node Type": "Index Scan", "Index Name": "ix_a", "Relation Name": "fact_reading"},
    ]}

    assert plan_nodes(plan) == [
        "Hash Join", "Seq Scan on dim_station", "Index Scan using ix_a on fact_reading"]


def test_step9_indexes_exist(db):
    names = {row[0] for row in db.execute(
        "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")}

    assert {"ix_fact_observed_pollutant", "ix_rejected_source_file"} <= names


def test_latest_hour_query_can_use_the_time_index(db):
    nodes = scans_without_seq_scan(db, QUERIES["latest_hour_top_pm25"])

    assert any("ix_fact_observed_pollutant" in node for node in nodes)


def test_rejection_lookup_can_use_its_index(db):
    nodes = scans_without_seq_scan(db, QUERIES["rejections_for_file"])

    assert any("ix_rejected_source_file" in node for node in nodes)


def test_benchmark_data_obeys_the_real_constraints(db):
    # The generated readings must pass the same checks as real ones, or the timings mean little.
    db.execute(fill_sql(stations=5, days=1))

    stations, readings, missing = db.execute(
        "SELECT COUNT(DISTINCT station_id), COUNT(*), COUNT(*) FILTER (WHERE avg_value IS NULL) "
        "FROM fact_reading"
    ).fetchone()

    assert stations == 5
    assert readings == 5 * 7 * 25
    assert 0 <= missing < readings


def test_every_benchmark_query_runs(db):
    db.execute(fill_sql(stations=5, days=1))

    for sql in QUERIES.values():
        db.execute(sql).fetchall()
