"""Step 12: the read-only queries behind the dashboard. Each returns a pandas DataFrame.

The connection is opened read-only, so nothing the dashboard does can change data.
"""
import pandas as pd
import psycopg

from check_db import get_conninfo

READ_ONLY = "-c default_transaction_read_only=on"


def connect() -> psycopg.Connection:
    return psycopg.connect(get_conninfo(), options=READ_ONLY)


def frame(sql: str, params: tuple = ()) -> pd.DataFrame:
    with connect() as conn:
        cursor = conn.execute(sql, params)
        columns = [column.name for column in cursor.description]
        return pd.DataFrame(cursor.fetchall(), columns=columns)


def freshness() -> pd.DataFrame:
    """The newest hour loaded: its time in IST, stations reporting and share of NA readings."""
    return frame("""
        SELECT observed_at AT TIME ZONE 'Asia/Kolkata' AS hour_ist,
               stations, readings, pct_missing::float AS pct_missing
        FROM v_hourly_quality
        ORDER BY observed_at DESC
        LIMIT 1""")


def hourly_quality() -> pd.DataFrame:
    return frame("""
        SELECT observed_at AT TIME ZONE 'Asia/Kolkata' AS hour_ist,
               stations, readings, readings_missing, pct_missing::float AS pct_missing
        FROM v_hourly_quality
        ORDER BY observed_at""")


def pollutants() -> list[str]:
    return frame("SELECT code FROM dim_pollutant ORDER BY code")["code"].tolist()


def cities() -> list[str]:
    return frame("SELECT DISTINCT city FROM dim_station ORDER BY city")["city"].tolist()


def city_trend(city: str, pollutant: str) -> pd.DataFrame:
    """The city's mean value per hour; NA readings are left out of the mean but counted."""
    return frame("""
        SELECT observed_at AT TIME ZONE 'Asia/Kolkata' AS hour_ist,
               mean_avg_value::float AS mean_value,
               readings_with_value, readings
        FROM v_city_hourly
        WHERE city = %s AND pollutant = %s
        ORDER BY observed_at""", (city, pollutant))


def top_stations(pollutant: str, limit: int = 10) -> pd.DataFrame:
    """Highest values in the latest hour, for one pollutant."""
    return frame("""
        SELECT station_name, city, state, avg_value::float AS value,
               observed_at_ist AS hour_ist
        FROM v_reading
        WHERE pollutant = %s
          AND observed_at = (SELECT MAX(observed_at) FROM fact_reading)
          AND avg_value IS NOT NULL
        ORDER BY avg_value DESC
        LIMIT %s""", (pollutant, limit))


def last_runs(limit: int = 5) -> pd.DataFrame:
    return frame("""
        SELECT run_id, run_mode, status,
               started_at AT TIME ZONE 'Asia/Kolkata' AS started_ist,
               clean_readings, stations, warning
        FROM pipeline_run
        ORDER BY run_id DESC
        LIMIT %s""", (limit,))
