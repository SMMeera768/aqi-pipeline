"""Step 9: build a separate benchmark database with a month of generated readings.

It never touches the real aqi database. By default it applies the migrations before
005 (the index migration), so you can measure "before indexes" first.
"""
import argparse
import os

import psycopg
from dotenv import load_dotenv

from check_db import get_conninfo
from load import PROJECT_DIR

BENCH_DB = "aqi_bench"
STATIONS = 550
DAYS = 30  # about 470 MB; use --days for a smaller database


def fill_sql(stations: int, days: int) -> str:
    """The SQL that fills the database. Both values are whole numbers, so building text is safe."""
    return f"""
INSERT INTO dim_station (station_name, city, state, country, latitude, longitude, last_seen_at)
SELECT format('BENCH Station %s', i),
       CASE WHEN i % 50 = 0 THEN 'Coimbatore' ELSE format('City %s', i % 120) END,
       format('State %s', i % 30), 'India', 8 + i * 0.01, 70 + i * 0.01, now()
FROM generate_series(1, {int(stations)}) AS i;

INSERT INTO fact_reading
    (station_id, pollutant_id, observed_at, min_value, max_value, avg_value, source_file, fetched_at)
SELECT s.station_id, p.pollutant_id, h, r.v - 1, r.v + 1, r.v,
       format('bench/%s.json', to_char(h, 'YYYYMMDDHH24')), h + interval '40 minutes'
FROM dim_station s
CROSS JOIN dim_pollutant p
CROSS JOIN generate_series(now() - interval '{int(days)} days', now(), interval '1 hour') AS h
CROSS JOIN LATERAL (
    SELECT CASE WHEN random() < 0.075 THEN NULL
                ELSE (1 + floor(random() * 400))::numeric END AS v
    WHERE s.station_id > 0  -- ties the subquery to each row, so random() runs per reading
) AS r;

INSERT INTO rejected_reading (raw_record, reason, source_file)
SELECT jsonb_build_object('n', n), 'bench rejection', format('bench/%s.json', n % 720)
FROM generate_series(1, 20000) AS n;

ANALYZE;
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the benchmark database.")
    parser.add_argument("--up-to", default="004", help="apply migrations up to this number")
    parser.add_argument("--days", type=int, default=DAYS, help="how many days of hourly readings")
    args = parser.parse_args()
    load_dotenv()
    with psycopg.connect(get_conninfo(), autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (BENCH_DB,)
        ).fetchone()
        if exists:
            raise SystemExit(f"{BENCH_DB} already exists. Drop it first if you want a fresh one.")
        admin.execute(f'CREATE DATABASE "{BENCH_DB}"')
    os.environ["POSTGRES_DB"] = BENCH_DB
    with psycopg.connect(get_conninfo(), autocommit=True) as conn:
        for path in sorted((PROJECT_DIR / "sql").glob("*.sql")):
            if path.name[:3] <= args.up_to:
                conn.execute(path.read_text(encoding="utf-8"))
                print(f"Applied {path.name}")
        conn.execute(fill_sql(STATIONS, args.days))
        readings = conn.execute("SELECT COUNT(*) FROM fact_reading").fetchone()[0]
        size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
    print(f"{BENCH_DB}: {readings:,} readings, {size}")


if __name__ == "__main__":
    main()
