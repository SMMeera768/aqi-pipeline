# India Air Quality Data Pipeline

[![CI](https://github.com/SMMeera768/aqi-pipeline/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/SMMeera768/aqi-pipeline/actions/workflows/ci.yml)

A Python and PostgreSQL pipeline that downloads hourly air-quality readings for about 550 monitoring
stations across India from the government's open data API (data.gov.in, CPCB), cleans and checks every
record, and loads it into a star-schema database that is safe to reload. Every run is recorded, the
important queries are indexed from measurements, and a Streamlit dashboard shows the results.

**Status:** Steps 1–5, 7, 8, 9, 11 and 12 are done. Step 6 (raw files in Amazon S3) is built and tested
against a simulated S3, but real AWS access is waiting on an AWS Support case. Step 10 (deploying to
AWS) hasn't started for the same reason.

## Architecture

```mermaid
flowchart LR
    API["data.gov.in API<br/>(CPCB hourly readings)"] --> ING["ingest.py<br/>one request, retries,<br/>integrity checks"]
    ING --> RAW["Raw JSON snapshots<br/>data/raw/ (never changed)"]
    RAW -. "Step 6, pending AWS" .-> S3["Amazon S3<br/>raw zone"]
    RAW --> TR["transform.py<br/>types, NA to NULL,<br/>rules, duplicates"]
    TR --> LD["load.py<br/>staging + upserts<br/>in one transaction"]
    TR --> REJ[("rejected_reading")]
    LD --> DB[("PostgreSQL 16<br/>star schema")]
    RUN["run_pipeline.py<br/>lock + run history"] --> ING
    RUN --> LD
    DB --> V["Views + daily<br/>materialized view"]
    V --> DASH["Streamlit dashboard"]
```

## What it does

| Stage | Files | What happens |
| --- | --- | --- |
| Extract | `src/ingest.py` | One API request for every record, with timeouts, retries (5xx, network errors and HTTP 429 with `Retry-After`) and checks that the count matches the API's total. Saves the response untouched. |
| Transform | `src/transform.py` | Required fields, known pollutant codes, coordinate ranges, exact decimals, `NA` → NULL (never 0), min ≤ avg ≤ max, the database's numeric limits, exact and conflicting duplicates. Bad records are kept with a reason. |
| Load | `src/load.py` | Bulk `COPY` into a staging table, then upserts on (station, pollutant, hour). Reloading a file changes nothing; a newer snapshot updates changed values; an older one never overwrites newer data. |
| Run | `src/run_pipeline.py` | One command for the whole pipeline. Each run is recorded in `pipeline_run`; an advisory lock stops overlapping runs; crashed runs are marked abandoned; low station coverage gives a warning. |
| Analyse | `sql/004_analytics_views.sql`, `queries/analytics.sql` | Readable views, a daily summary by Indian calendar day, and seven analysis queries (window functions, CTEs, medians). |
| Performance | `sql/005_indexes.sql`, `src/benchmark.py` | Indexes chosen by timing queries on 2.78 million generated readings. |
| Dashboard | `src/dashboard.py` | Latest hour, coverage, a city's trend, top stations and recent runs, over a read-only connection. |

## Data model

```mermaid
erDiagram
    dim_station ||--o{ fact_reading : has
    dim_pollutant ||--o{ fact_reading : has
    dim_station {
        int station_id PK
        text station_name UK
        text city
        text state
        numeric latitude
        numeric longitude
        timestamptz last_seen_at
    }
    dim_pollutant {
        int pollutant_id PK
        text code UK
        text unit "unverified"
    }
    fact_reading {
        bigint reading_id PK
        int station_id FK
        int pollutant_id FK
        timestamptz observed_at
        numeric min_value
        numeric max_value
        numeric avg_value
        text source_file
        timestamptz fetched_at
    }
```

`fact_reading` has one row per station, pollutant and hour, enforced by a unique constraint. Check
constraints refuse negative values and min > avg > max. `rejected_reading` keeps failed records as JSONB
with a reason and source file, and `pipeline_run` keeps one row per run.

## Results so far (four snapshots, 26–28 Dec 2026)

| Measure | Value |
| --- | --- |
| Raw records processed | 15,470 |
| Exact duplicates removed (from an early paging bug) | 114 |
| Readings stored | 15,356 |
| Readings with no value (NA, stored as NULL) | 1,114 |
| Stations | 567 |
| Rejected records | 0 |
| Reloading the same file | 0 inserted, 0 updated, every reading unchanged |
| Automated tests | 205 (169 without the unfinished Step 6 files, which is what CI runs) |

Query speed on a benchmark database of 2,775,850 generated readings (median of 5 runs):

| Query | Before indexes | After |
| --- | --- | --- |
| Latest hour, top 10 PM2.5 | 222.54 ms | 0.55 ms |
| Data quality, last 24 hours | 445.84 ms | 44.04 ms |
| Rejected records for one file | 1.06 ms | 0.07 ms |
| One station's latest readings | 7.71 ms | 8.08 ms (already indexed) |
| One city's full history | 319.58 ms | 258.54 ms; 98.3 ms with the SSD setting `random_page_cost = 1.1` |

## Running it

Needs Python 3.12, Docker Desktop and a free data.gov.in API key.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dashboard.txt -r requirements-dev.txt
copy .env.example .env          # then fill in your own values
docker compose up -d            # PostgreSQL 16
python src/apply_schema.py      # create or update every table and view
python src/run_pipeline.py      # download, clean, load and record one run
python src/refresh_views.py     # update the daily summary
streamlit run src/dashboard.py  # open the dashboard
```

Other commands:

| Command | What it does |
| --- | --- |
| `python src/run_pipeline.py --file data/raw/<day>/<file>.json` | Load an existing snapshot instead of calling the API |
| `python src/run_transform.py` | Quality report for the newest snapshot, without loading |
| `python -m pytest -v` | All tests; database tests use throwaway databases |
| `ruff check src tests` | Style and common-bug checks |
| `python src/make_bench_db.py` then `python src/benchmark.py before` | Build the benchmark database and time the key queries |

## Testing and CI

Tests cover the API client (mocked), every cleaning rule, loading and reloading, run history, the views,
the indexes and the dashboard. Tests that need PostgreSQL create a uniquely named throwaway database and
always drop it, so real data is never touched. GitHub Actions (`.github/workflows/ci.yml`) runs `ruff` and
the full test suite against a PostgreSQL 16 service container on every push and pull request.

## Known limits and assumptions

- **Units are unverified.** The API doesn't state them; the values look like AQI sub-indices, but that
  isn't confirmed. They are stored as `unverified` and never labelled as concentrations or AQI categories.
- **Time zone is assumed.** Source timestamps have no zone; they are read as IST based on fetch-time
  evidence.
- **The first two snapshots are incomplete,** from a paging bug that has since been fixed.
- **AWS is pending.** S3 storage and backfill are built and tested against `moto`, but not yet against
  real AWS.
- Passing validation means the data follows the rules, not that every sensor is accurate.

## Project log

`PROBLEMS.md` records every problem met in each step, its cause, the fix and how it was verified.
