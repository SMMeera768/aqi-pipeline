"""Step 4: clean one raw snapshot and print a quality report. Writes nothing."""

import json
import sys
from collections import Counter
from pathlib import Path

from transform import station_conflicts, transform_snapshot

RAW_DIR = Path("data/raw")


def latest_raw_file() -> Path:
    files = sorted(RAW_DIR.glob("*/*.json"))

    if not files:
        raise SystemExit("No raw files yet. Run src/ingest.py first.")

    return files[-1]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else latest_raw_file()

    data = json.loads(path.read_text(encoding="utf-8"))

    records = data["records"]

    clean, rejected, exact_duplicates = transform_snapshot(records,
                                                            source_file=path.as_posix())

    print(f"File: {path}")
    print(f"Raw records:       {len(records)}")
    print(f"Clean readings:    {len(clean)}")
    print(f"Exact duplicates:  {exact_duplicates}")
    print(f"Rejected:          {len(rejected)}")

    for reason, count in Counter(r["reason"].split(":")[0] for r in
                                 rejected).most_common():
        print(f"  {count:>5}  {reason}")

    print(f"Readings with no values (NA): {sum(1 for r in clean if r.avg_value is None)}")

    print(f"Stations: {len({r.station_name for r in clean})}")

    times = sorted({r.observed_at for r in clean})

    if times:
        print(f"Observed at: {times[0]} to {times[-1]}")

    conflicts = station_conflicts(clean)

    print(f"Stations with conflicting details: {len(conflicts)}")

    for name in conflicts[:5]:
        print(f"  {name}")


if __name__ == "__main__":
    main()
