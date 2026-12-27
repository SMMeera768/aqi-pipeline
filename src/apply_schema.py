"""Create or update the tables by running every file in sql/ in order. Safe
to run again."""

from pathlib import Path

import psycopg
from dotenv import load_dotenv

from check_db import get_conninfo

SQL_DIR = Path("sql")


def main() -> None:
    load_dotenv()

    files = sorted(SQL_DIR.glob("*.sql"))

    with psycopg.connect(get_conninfo()) as conn:
        for path in files:
            conn.execute(path.read_text(encoding="utf-8"))
            print(f"Applied {path.name}")

        tables = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        ).fetchall()

        pollutants = conn.execute(
            "SELECT COUNT(*) FROM dim_pollutant"
        ).fetchone()[0]

    print("Schema applied. Tables:", ", ".join(name for (name,) in tables))
    print(f"Pollutants seeded: {pollutants}")


if __name__ == "__main__":
    main()
