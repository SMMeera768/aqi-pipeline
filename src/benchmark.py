"""Step 9: time the pipeline's key queries with EXPLAIN ANALYZE and show the plan chosen.

Run it against the benchmark database:  python src/benchmark.py before
then apply the index migration and run: python src/benchmark.py after
"""
import argparse
import json
import os
import statistics

import psycopg
from dotenv import load_dotenv

from check_db import get_conninfo
from load import PROJECT_DIR

RUNS = 5
RESULTS_DIR = PROJECT_DIR / "data" / "bench"

QUERIES = {
    "latest_hour_top_pm25": """
        SELECT station_name, avg_value FROM v_reading
        WHERE pollutant = 'PM2.5'
          AND observed_at = (SELECT MAX(observed_at) FROM fact_reading)
          AND avg_value IS NOT NULL
        ORDER BY avg_value DESC LIMIT 10""",
    "last_24h_quality": """
        SELECT * FROM v_hourly_quality
        WHERE observed_at >= (SELECT MAX(observed_at) FROM fact_reading) - interval '24 hours'""",
    "coimbatore_history": """
        SELECT pollutant, observed_at, avg_value FROM v_reading
        WHERE city = 'Coimbatore' ORDER BY pollutant, observed_at""",
    "one_station_latest": """
        SELECT * FROM v_latest_reading WHERE station_id = 275""",
    "rejections_for_file": """
        SELECT COUNT(*) FROM rejected_reading WHERE source_file = 'bench/42.json'""",
}


def plan_nodes(plan: dict) -> list[str]:
    """Flatten a JSON plan into lines like 'Index Scan using ix_name on fact_reading'."""
    name = plan["Node Type"]
    if "Index Name" in plan:
        name += f" using {plan['Index Name']}"
    if "Relation Name" in plan:
        name += f" on {plan['Relation Name']}"
    nodes = [name]
    for child in plan.get("Plans", []):
        nodes += plan_nodes(child)
    return nodes


def measure(conn, sql: str) -> dict:
    times = []
    for _ in range(RUNS):
        result = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql).fetchone()[0][0]
        times.append(result["Execution Time"])
    scans = [n for n in plan_nodes(result["Plan"]) if "Scan" in n]
    return {"median_ms": round(statistics.median(times), 2), "scans": scans}


def main() -> None:
    parser = argparse.ArgumentParser(description="Time the key queries.")
    parser.add_argument("label", help="a name for this run, such as before or after")
    parser.add_argument("--database", default="aqi_bench")
    args = parser.parse_args()
    load_dotenv()
    os.environ["POSTGRES_DB"] = args.database
    with psycopg.connect(get_conninfo(), autocommit=True) as conn:
        results = {name: measure(conn, sql) for name, sql in QUERIES.items()}
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / f"{args.label}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    before_path = RESULTS_DIR / "before.json"
    before = json.loads(before_path.read_text(encoding="utf-8")) if before_path.exists() else {}
    for name, result in results.items():
        line = f"{name:<22} {result['median_ms']:>10.2f} ms"
        if args.label != "before" and name in before and result["median_ms"] > 0:
            line += f"   ({before[name]['median_ms'] / result['median_ms']:.0f}x vs before)"
        print(line)
        for scan in result["scans"]:
            print(f"    {scan}")


if __name__ == "__main__":
    main()
