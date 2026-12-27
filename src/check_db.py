import os

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo

load_dotenv()


def get_conninfo() -> str:
    # Escapes spaces and quotes. Without that, a password containing a space
    # fails, and the error message repeats part of it.
    return make_conninfo(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def main() -> None:
    with psycopg.connect(get_conninfo()) as conn:
        version = conn.execute("SELECT version();").fetchone()[0]
        print("Connected to:", version)


if __name__ == "__main__":
    main()
