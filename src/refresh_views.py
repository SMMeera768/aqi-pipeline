"""Step 8: refresh the stored (materialized) views after new data is loaded. Safe to run any time."""

import psycopg
from dotenv import load_dotenv

from check_db import get_conninfo

MATERIALIZED_VIEWS = ["mv_station_daily"]


def refresh_all(conn) -> dict[str, int]:
    """Refresh every materialized view; returns its row count afterwards."""

    counts = {}

    for name in MATERIALIZED_VIEWS:
        conn.execute(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {name}")
        counts[name] = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]

    return counts


def main() -> None:
    load_dotenv()

    with psycopg.connect(get_conninfo(), autocommit=True) as conn:
        for name, rows in refresh_all(conn).items():
            print(f"Refreshed {name}: {rows} rows")


if __name__ == "__main__":
    main()
