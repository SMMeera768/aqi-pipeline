"""Step 5: load one raw snapshot into PostgreSQL. Safe to run again on the
same file."""

import json
import sys
from datetime import datetime
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

from check_db import get_conninfo
from run_transform import latest_raw_file
from transform import station_conflicts, transform_snapshot

PROJECT_DIR = Path(__file__).resolve().parents[1]


CREATE_STAGE = """
CREATE TEMP TABLE stage_reading (
    station_name   TEXT,
    city           TEXT,
    state          TEXT,
    country        TEXT,
    latitude       NUMERIC(9, 6),
    longitude      NUMERIC(9, 6),
    pollutant_code TEXT,
    observed_at    TIMESTAMPTZ,
    min_value      NUMERIC(10, 2),
    max_value      NUMERIC(10, 2),
    avg_value      NUMERIC(10, 2)
)
"""


UNKNOWN_POLLUTANTS = """
SELECT DISTINCT s.pollutant_code
FROM stage_reading s
LEFT JOIN dim_pollutant p ON p.code = s.pollutant_code
WHERE p.pollutant_id IS NULL
"""


UPSERT_STATIONS = """
INSERT INTO dim_station AS d
    (station_name, city, state, country, latitude, longitude, last_seen_at)
SELECT DISTINCT station_name, city, state, country, latitude, longitude, %(fetched_at)s
FROM stage_reading
ON CONFLICT (station_name) DO UPDATE
SET city = EXCLUDED.city,
    state = EXCLUDED.state,
    country = EXCLUDED.country,
    latitude = EXCLUDED.latitude,
    longitude = EXCLUDED.longitude,
    last_seen_at = EXCLUDED.last_seen_at
WHERE EXCLUDED.last_seen_at >= COALESCE(d.last_seen_at, '-infinity')
AND (d.city, d.state, d.country, d.latitude, d.longitude, d.last_seen_at)
IS DISTINCT FROM
    (EXCLUDED.city, EXCLUDED.state, EXCLUDED.country,
     EXCLUDED.latitude, EXCLUDED.longitude, EXCLUDED.last_seen_at)
RETURNING (xmax = 0) AS inserted
"""


UPSERT_READINGS = """
INSERT INTO fact_reading AS f
    (station_id, pollutant_id, observed_at, min_value, max_value, avg_value,
     source_file, fetched_at)
SELECT d.station_id, p.pollutant_id, s.observed_at, s.min_value, s.max_value,
       s.avg_value,
       %(source_file)s, %(fetched_at)s
FROM stage_reading s
JOIN dim_station d ON d.station_name = s.station_name
JOIN dim_pollutant p ON p.code = s.pollutant_code
ON CONFLICT ON CONSTRAINT uq_reading DO UPDATE
SET min_value = EXCLUDED.min_value,
    max_value = EXCLUDED.max_value,
    avg_value = EXCLUDED.avg_value,
    source_file = EXCLUDED.source_file,
    fetched_at = EXCLUDED.fetched_at,
    loaded_at = now()
WHERE EXCLUDED.fetched_at >= COALESCE(f.fetched_at, '-infinity')
AND (f.min_value, f.max_value, f.avg_value)
IS DISTINCT FROM
    (EXCLUDED.min_value, EXCLUDED.max_value, EXCLUDED.avg_value)
RETURNING (xmax = 0) AS inserted
"""


# Runs after UPSERT_READINGS, which skips readings whose values did not change.
# Any stored reading that is still older than this fetch therefore has the same
# values, so record that this newer snapshot confirmed them. Without this, a
# fetch from in between could later overwrite the value.
CONFIRM_READINGS = """
UPDATE fact_reading AS f
SET source_file = %(source_file)s,
    fetched_at = %(fetched_at)s
FROM stage_reading s
JOIN dim_station d ON d.station_name = s.station_name
JOIN dim_pollutant p ON p.code = s.pollutant_code
WHERE f.station_id = d.station_id
AND f.pollutant_id = p.pollutant_id
AND f.observed_at = s.observed_at
AND COALESCE(f.fetched_at, '-infinity') < %(fetched_at)s
"""


def source_name(path: Path) -> str:
    """The file's path from the project folder, however it was typed."""

    path = path.resolve()

    if path.is_relative_to(PROJECT_DIR):
        path = path.relative_to(PROJECT_DIR)

    return path.as_posix()


def read_snapshot(path: Path) -> tuple[list[dict], datetime]:
    data = json.loads(path.read_text(encoding="utf-8"))
    fetched_at = datetime.fromisoformat(data["fetched_at"])

    if fetched_at.tzinfo is None:
        raise ValueError(f"fetched_at has no timezone: {data['fetched_at']}")

    return data["records"], fetched_at


def load_snapshot(conn, clean: list, rejected: list, source_file: str,
                  fetched_at: datetime) -> dict:
    """Upsert one snapshot inside the caller's transaction. The caller
    commits."""

    conflicts = station_conflicts(clean)

    if conflicts:
        raise ValueError(f"stations with conflicting details, not loading: {conflicts[:5]}")

    with conn.cursor() as cur:
        cur.execute(CREATE_STAGE)

        with cur.copy("COPY stage_reading FROM STDIN") as copy:
            for r in clean:
                copy.write_row((r.station_name, r.city, r.state, r.country,
                                r.latitude, r.longitude, r.pollutant_code,
                                r.observed_at,
                                r.min_value, r.max_value, r.avg_value))

        unknown = cur.execute(UNKNOWN_POLLUTANTS).fetchall()

        if unknown:
            raise ValueError(f"pollutants missing from dim_pollutant: {[code for (code,) in unknown]}")

        stations = cur.execute(
            UPSERT_STATIONS, {"fetched_at": fetched_at}
        ).fetchall()

        readings = cur.execute(
            UPSERT_READINGS,
            {"source_file": source_file, "fetched_at": fetched_at}
        ).fetchall()

        confirmed = cur.execute(
            CONFIRM_READINGS,
            {"source_file": source_file, "fetched_at": fetched_at}
        ).rowcount

        cur.execute(
            "DELETE FROM rejected_reading WHERE source_file = %s",
            (source_file,)
        )

        cur.executemany(
            "INSERT INTO rejected_reading (raw_record, reason, source_file) "
            "VALUES (%s, %s, %s)",
            [(Jsonb(r["raw_record"]), r["reason"], r["source_file"]) for r in rejected],
        )

        cur.execute("DROP TABLE stage_reading")

    inserted = sum(1 for (new,) in readings if new)

    return {
        "stations_new": sum(1 for (new,) in stations if new),
        "stations_updated": sum(1 for (new,) in stations if not new),
        "readings_inserted": inserted,
        "readings_updated": len(readings) - inserted,
        "readings_confirmed": confirmed,
        "readings_unchanged": len(clean) - len(readings) - confirmed,
        "rejected": len(rejected),
    }


def main() -> None:
    load_dotenv()

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_raw_file()

    records, fetched_at = read_snapshot(path)

    source_file = source_name(path)

    clean, rejected, exact_duplicates = transform_snapshot(records, source_file)

    with psycopg.connect(get_conninfo()) as conn:
        counts = load_snapshot(conn, clean, rejected, source_file, fetched_at)

    print(f"File: {source_file} (fetched {fetched_at})")
    print(f"Clean: {len(clean)} | Exact duplicates skipped: {exact_duplicates}")

    for name, value in counts.items():
        print(f"  {name:<20} {value}")


if __name__ == "__main__":
    main()
