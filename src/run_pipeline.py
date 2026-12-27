"""Step 7: run ingest and load as one recorded pipeline run.

Every run gets a row in pipeline_run: running, then succeeded, failed or skipped.
Only one run at a time: a second run while one is active is recorded as skipped.
"""

import argparse
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path
from urllib.parse import quote

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb

from check_db import get_conninfo
from load import PROJECT_DIR, load_snapshot, read_snapshot, source_name
from transform import transform_snapshot

RAW_DIR = PROJECT_DIR / "data" / "raw"
LOCK_KEY = 7_2026  # any fixed number; every pipeline run asks for this same lock
MIN_STATION_SHARE = 0.8  # warn if a run covers fewer than 80% of the last good run's stations
SECRETS = ("DATA_GOV_API_KEY", "POSTGRES_PASSWORD")


def redact(text: str) -> str:
    """Remove secrets and web addresses, so an error is safe to print and store."""

    for name in SECRETS:
        value = os.environ.get(name)

        if value:
            text = text.replace(value, "***").replace(quote(value, safe=""), "***")

    text = re.sub(r"\w+://\S+", "[address removed]", text)

    return re.sub(r"(?i)(api-key|password)=[^\s&]+", r"\1=***", text)


def raw_files() -> set[Path]:
    return set(RAW_DIR.glob("*/*.json"))


def run_ingest() -> Path:
    """Run ingest.py as its own process and return the one snapshot it created."""

    before = raw_files()

    result = subprocess.run(
        [sys.executable, str(PROJECT_DIR / "src" / "ingest.py")],
        cwd=PROJECT_DIR, capture_output=True, text=True, errors="replace",
    )

    if result.returncode != 0:
        # The last line is the error itself; the rest is logs and a traceback.
        lines = result.stderr.strip().splitlines() or ["no error message"]
        raise RuntimeError(redact(f"ingest.py failed with exit code {result.returncode}: {lines[-1]}"))

    new_files = sorted(raw_files() - before)

    if len(new_files) != 1:
        raise RuntimeError(f"expected 1 new snapshot from ingest.py, found {len(new_files)}")

    return new_files[0]


def start_run(track, mode: str) -> int | None:
    """Take the run lock and open a run row. Returns None if another run holds the lock."""

    got_lock = track.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]

    if not got_lock:
        track.execute(
            "INSERT INTO pipeline_run (run_mode, status, finished_at, error) "
            "VALUES (%s, 'skipped', now(), 'another run was in progress')",
            (mode,),
        )
        return None

    track.execute(
        "UPDATE pipeline_run SET status = 'abandoned', finished_at = now(), "
        "error = 'process stopped before finishing' WHERE status = 'running'"
    )

    return track.execute(
        "INSERT INTO pipeline_run (run_mode, status) VALUES (%s, 'running') RETURNING run_id",
        (mode,),
    ).fetchone()[0]


def coverage_warning(track, stations: int) -> str | None:
    """Compare station coverage with the last successful run."""

    row = track.execute(
        "SELECT stations FROM pipeline_run WHERE status = 'succeeded' AND stations IS NOT NULL "
        "ORDER BY started_at DESC LIMIT 1"
    ).fetchone()

    if row and stations < row[0] * MIN_STATION_SHARE:
        return f"only {stations} stations; the last successful run had {row[0]}"

    return None


def finish_run(track, run_id: int, status: str, details: dict, error: str | None = None) -> None:
    track.execute(
        """
        UPDATE pipeline_run
        SET status = %(status)s, finished_at = now(), source_file = %(source_file)s,
            fetched_at = %(fetched_at)s, raw_records = %(raw_records)s,
            clean_readings = %(clean_readings)s, exact_duplicates = %(exact_duplicates)s,
            rejected = %(rejected)s, stations = %(stations)s, load_counts = %(load_counts)s,
            warning = %(warning)s, error = %(error)s
        WHERE run_id = %(run_id)s
        """,
        {
            "run_id": run_id, "status": status, "error": error,
            "source_file": details.get("source_file"), "fetched_at": details.get("fetched_at"),
            "raw_records": details.get("raw_records"), "clean_readings": details.get("clean_readings"),
            "exact_duplicates": details.get("exact_duplicates"), "rejected": details.get("rejected"),
            "stations": details.get("stations"), "warning": details.get("warning"),
            "load_counts": Jsonb(details["load_counts"]) if "load_counts" in details else None,
        },
    )


def run_pipeline(snapshot: Path | None = None, mode: str = "manual") -> int | None:
    """Run once. Returns the run_id, or None if skipped. Re-raises any failure after recording it."""

    with psycopg.connect(get_conninfo(), autocommit=True) as track:
        run_id = start_run(track, mode)

        if run_id is None:
            print("Another pipeline run is in progress; this run was skipped.")
            return None

        details = {}

        try:
            path = snapshot if snapshot is not None else run_ingest()
            details["source_file"] = source_name(path)

            records, fetched_at = read_snapshot(path)
            details.update(fetched_at=fetched_at, raw_records=len(records))

            clean, rejected, duplicates = transform_snapshot(records, details["source_file"])
            stations = len({r.station_name for r in clean})
            details.update(clean_readings=len(clean), exact_duplicates=duplicates,
                           rejected=len(rejected), stations=stations)

            # Before the load, so that an error here cannot follow a commit.
            details["warning"] = coverage_warning(track, stations)

            with psycopg.connect(get_conninfo()) as conn:
                counts = load_snapshot(conn, clean, rejected, details["source_file"], fetched_at)

            # Leaving the block committed the load, so the counts are now true.
            details["load_counts"] = counts

        except Exception as error:
            message = redact(f"{type(error).__name__}: {error}")
            finish_run(track, run_id, "failed", details, message)
            print(f"Run {run_id} failed: {message}")
            raise

        try:
            finish_run(track, run_id, "succeeded", details)
        except Exception as error:
            raise RuntimeError(f"run {run_id}: the data was loaded, but the run "
                               "could not be recorded as succeeded") from error

    print(f"Run {run_id} succeeded: {details['source_file']}")

    for name, value in details["load_counts"].items():
        print(f"  {name:<20} {value}")

    if details["warning"]:
        print(f"  WARNING: {details['warning']}")

    return run_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the AQI pipeline once and record the run.")
    parser.add_argument("--file", type=Path, help="load this snapshot instead of calling the API")
    parser.add_argument("--mode", choices=["manual", "scheduled"], default="manual")
    args = parser.parse_args()

    load_dotenv()

    try:
        run_id = run_pipeline(args.file, "file" if args.file else args.mode)
    except Exception:
        # Python's own traceback would repeat any secret in the error message.
        print(redact(traceback.format_exc()), file=sys.stderr)
        sys.exit(1)

    if run_id is None:
        sys.exit(2)


if __name__ == "__main__":
    main()
