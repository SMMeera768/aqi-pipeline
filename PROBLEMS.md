# Problems and solutions

## Step 2: API ingest

### 1. Python indentation errors

- **Problem:** Some function definitions and the main execution block were indented incorrectly.
- **Solution:** Corrected the indentation so that functions are defined at the right scope and `main()` runs correctly.

### 2. API requests timed out

- **Problem:** Python requests to data.gov.in repeatedly failed with `ReadTimeout`.
- **What we checked:**
  - Reducing `PAGE_SIZE` from 500 to 100, and then to 5, did not help.
  - The same API URL worked in the browser.
  - A Python request to Google returned HTTP 200, so Python could reach the internet.
- **Solution:** Created a temporary diagnostic script, `src/test_api.py`, and added these request headers:

  ```python
  headers={
      "User-Agent": "AQI-Pipeline/1.0",
      "Accept": "application/json"
  }
  ```

  The API then returned HTTP 200. The same headers were added to `src/ingest.py` and `PAGE_SIZE` was restored to 500.
- **Result:** Downloaded 3,941 records across eight pages.
- **Root cause:** Not conclusively established. The header change appeared to resolve the issue.
- **Cleanup:** `src/test_api.py` only requested five records and printed the status code and record count. It was deleted once `src/ingest.py` worked.

### 3. Error messages could expose the API key

- **Problem:** The API key is part of the request URL, so logging a raw request exception could expose it.
- **Solution:** Network errors are now logged by exception class name only. HTTP 4xx responses are handled explicitly, so the error message contains the status code but not the URL.

### 4. Missing measurement values

- **Problem:** The raw data contains the string `"NA"` 299 times in each of the `min_value`, `max_value` and `avg_value` columns.
- **Planned solution (not implemented yet):** In Step 4, convert `"NA"` to a missing value that is stored as SQL `NULL`, not zero.

### 5. Incomplete downloads were saved as successful

- **Problem:** `fetch_all()` stopped at any empty page, even if it had fewer records than the API's `total`. The partial data was then saved as a normal snapshot. A response with no `total` field was treated as `total = 0`, which hid the same problem.
- **Solution:** `fetch_all()` now raises an error if it receives fewer records than `total`, or if `total` is missing. Nothing is saved in either case. A dataset with `total = 0` is still accepted as empty.

### 6. Reading the data in pages repeated some records and missed others

- **Problem:** The first two snapshots were downloaded in eight pages of 500. Both contain exact duplicate records, and every duplicate pair is split across two pages. The record count still equalled `total`, so the check in problem 5 could not detect it.
- **Confirmed by testing the API on 2026-12-27:**
  - `limit=5000` is respected. One request returned all 3,843 records, and all were unique.
  - Two such requests returned the same records in a different order.
  - Reading the same data in eight pages returned 3,843 records, but only 3,777 were unique. The other 66 were missing.
  - `total` grew from 3,147 to 3,843 over a few requests, then stayed there. A request made during that time returned an incomplete dataset with no error.
- **Root cause:** The record order changes between requests, so page boundaries do not line up. The API's internal reason for this is unknown.
- **Assumption:** `total` grew because the API was loading a new hour of data. The records were all for a new hour, but no documentation confirms how the reload works.
- **Solution:** `fetch_all()` now downloads everything in one request (`PAGE_SIZE = 5000`). It saves nothing and raises an error if:
  - the number of records differs from `total`;
  - two records share the same `station`, `pollutant_id` and `last_update`. Exact and conflicting duplicates are counted separately;
  - `total` has changed when it is checked again 10 seconds later.
- **Option not used:** `sort[station]=asc` appeared to sort the results, but we found no official documentation for it, and one request does not need it.

| Snapshot (UTC) | Method | Records | Unique | Repeated | Stations with all 7 pollutants |
|---|---|---:|---:|---:|---:|
| 2026-12-26 15:09 | 8 pages | 3,941 | 3,899 | 42 | 540 of 563 |
| 2026-12-27 13:57 | 8 pages | 3,864 | 3,792 | 72 | 512 of 552 |
| 2026-12-27 14:04 | 1 request | 3,843 | 3,843 | 0 | 549 of 549 |

**Remaining limitations:**

- The first two snapshots are unchanged and still incomplete. Step 4 should not treat them as complete, and must handle their duplicates because `uq_reading` rejects them.
- If the dataset grows beyond 5,000 records, ingestion will fail with an "Incomplete download" error until `PAGE_SIZE` is raised. The API's maximum limit is unknown.
- If a reload pauses for more than 10 seconds, the check could miss it.
- If a run fails because `total` changed, it must be started again a few minutes later. This is not automatic.

### 7. `last_update` has no documented timezone

- **Assumption:** `last_update` is in IST (`Asia/Kolkata`). This is an inference, not an officially verified definition.
- **Evidence:** The first raw file was fetched at 2026-12-26 15:09 UTC, which is 20:39 IST. Its records say `26-12-2026 20:00:00`. As IST, that is 39 minutes before the fetch. As UTC, it would be almost five hours in the future.

### Failure test results (2026-12-27)

The automated tests are in `tests/test_ingest.py`. They use mocked API responses and a fake key, so they need no network access. Run them from the project root:

```powershell
venv\Scripts\python.exe -m unittest discover -s tests -v
```

All 17 tests passed. The tests for duplicates and a changing `total` fail against the previous version of `fetch_all()`.

| Test | Result |
|---|---|
| HTTP 400, 401, 403, 404 and 429 fail after one request | Pass |
| A timeout is retried, then succeeds | Pass |
| Repeated timeouts or connection errors stop after 3 attempts | Pass |
| HTTP 5xx is retried, and gives up after 3 attempts | Pass |
| An empty or short response, or a missing `total`, saves nothing | Pass |
| Overlapping data, exact duplicates and conflicting duplicates save nothing | Pass |
| A change in `total` saves nothing | Pass |
| Unique records and legitimately empty datasets are saved | Pass |
| All data is requested at once, with a limit of 5,000 | Pass |
| The API key does not appear in errors, logs or snapshots | Pass |

Live checks on the same day:

- **Invalid key**, set for one process only: failed with `API request failed: HTTP 403` and saved nothing.
- **Real key, paged version:** downloaded 3,864 records after one real `ConnectionError` that the retry recovered from. This is the 13:57 snapshot above, which has repeated records.
- **Real key, single-request version:** downloaded 3,843 unique records. This is the 14:04 snapshot above.

## Step 3: Star schema and constraints

### 1. Long `psql` output opened a pager

- **Problem:** The output of `\d fact_reading` was too long for the VS Code terminal, so `psql` opened it in a pager.
- **Solution:** Turn the pager off for the session with `\pset pager off`.

### 2. SQL syntax error near "q"

- **Problem:** `q` was typed after the pager had already closed. `psql` treated it as the start of an SQL statement, and the prompt changed from `aqi=#` to `aqi-#`. The next `INSERT` failed because the query buffer still contained the `q`.
- **Solution:** Clear the query buffer with `\r`, then run the `INSERT` again.

### 3. The invalid range test reported a different constraint than expected

- **Problem:** Inserting min 30, max 20, avg 25 was expected to violate `ck_min_le_max`, but PostgreSQL reported `ck_avg_in_range`.
- **Cause:** The row breaks both constraints, and PostgreSQL reports only one violation per row. The schema is correct.
- **Solution:** Test `ck_min_le_max` on its own with min 30, max 20, avg `NULL`. A check that evaluates to `NULL` passes, so only `ck_min_le_max` fails.

Problems 1 to 3 did not require a change to the schema or the Python scripts.

### 4. Pollutant units could not be verified

- **Problem:** The seeded units (`ug/m3`, and `mg/m3` for CO) were provisional. No official source we could read states the unit of `min_value`, `max_value` and `avg_value`.
- **Evidence:** The values appear to be AQI sub-indices, not concentrations. They are all whole numbers from 0 to 500, and the median CO average is 41, which would be extremely high in mg/m3. This interpretation has not been officially verified.
- **Solution:** Set all seven units to `'unverified'` in `sql/001_schema.sql`. The existing rows needed a separate `UPDATE`, because `ON CONFLICT (code) DO NOTHING` skips them.
- **Rule for later steps:** Do not use these values as pollutant concentrations in any calculation until the unit is verified.
