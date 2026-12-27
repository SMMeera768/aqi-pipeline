"""Step 3: create the tables from sql/001_schema.sql.
Safe to run again.
"""

from pathlib import Path

import psycopg
from dotenv import load_dotenv
from check_db import get_conninfo

SCHEMA_FILE = Path("sql/001_schema.sql")


def main() -> None:
    load_dotenv()

    sql = SCHEMA_FILE.read_text(encoding="utf-8")

    with psycopg.connect(get_conninfo()) as conn:
        conn.execute(sql)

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