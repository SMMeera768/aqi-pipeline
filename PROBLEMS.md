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

## Step 4: Transform and validation

Step 4 turns raw records into clean readings or rejected records. It writes nothing to the database.

- Run it on the newest snapshot: `python src/run_transform.py`
- Run it on another file: `python src/run_transform.py data/raw/2026-12-26/aqi_150922.json`
- Run all tests: `python -m pytest -v`. The `unittest` command in Step 2 still works, but runs only the ingestion tests.

### 1. pytest was not installed

**Problem:** The new tests need pytest, which was not in the virtual environment.

**Original error message:** `No module named pytest`

**Root cause (confirmed):** The Step 2 tests use Python's built-in `unittest`, so pytest had never been needed.

**Investigation:** Ran `python -m pytest --version` with the virtual environment's Python.

**Solution:** Installed pytest and added `pytest>=8.0` to `requirements.txt`.

**Reason for modification:** Anyone who installs from `requirements.txt` can now run the tests.

**Verification:** pytest 9.2.0 runs both the pytest tests and the older `unittest` tests.

**Learning outcome:** A tool installed by hand but missing from `requirements.txt` works on one computer only.

**Status:** Resolved.

### 2. Tests could not find `transform.py`

**Problem:** `tests/test_transform.py` failed when run on its own.

**Original error message:** `ModuleNotFoundError: No module named 'transform'`

**Root cause (confirmed):** Python does not search `src/` by default. `tests/test_ingest.py` adds `src/` to the search path itself, but `tests/test_transform.py` does not.

**Investigation:** Ran the new test file before and after adding `pytest.ini`.

**Solution:** Created `pytest.ini`:

```ini
[pytest]
pythonpath = src
```

**Reason for modification:** One setting covers every test file. `tests/test_ingest.py` did not need to change.

**Verification:** All 31 baseline tests passed (17 ingestion and 14 transformation).

**Learning outcome:** Python can only import modules from folders on its search path.

**Status:** Resolved.

### 3. Very large measurements passed validation but do not fit the database

**Problem:** A measurement of 100,000,000 was accepted as clean, but PostgreSQL cannot store it. No real record is affected: the largest value so far is 500. This was found by reviewing the code against the schema.

**Original error message (from PostgreSQL):** `numeric field overflow`

**Root cause (confirmed):** The measurement columns are `NUMERIC(10, 2)`, which holds at most 99,999,999.99. The transformation had no matching check.

**Investigation:** Converted test values to `NUMERIC(10, 2)` in a read-only database transaction.

**Original code:**

```python
if any(v < 0 for v in present):
    raise ValidationError("negative measurement")
```

**Modified code:**

```python
if any(v < 0 for v in present):
    raise ValidationError("negative measurement")

if any(v > MAX_MEASUREMENT for v in present):
    raise ValidationError(f"measurement too large: the database limit is {MAX_MEASUREMENT}")
```

`MAX_MEASUREMENT` is `Decimal("99999999.99")`.

**Solution:** Such a record is now rejected with a reason.

**Reason for modification:** Without the check, one bad value could make a Step 5 insert fail. The limit comes from the column size, not from an assumption about what the values mean.

**Verification:** The new test failed on the original code and passes now. The reports for all three snapshots did not change.

**Learning outcome:** Validation should cover the limits of the place where the data will be stored.

**Status:** Resolved.

### Snapshot results

| Metric | 2026-12-26 `aqi_150922` | 2026-12-27 `aqi_135713` | 2026-12-27 `aqi_140401` |
|---|---:|---:|---:|
| Raw records | 3,941 | 3,864 | 3,843 |
| Clean readings | 3,899 | 3,792 | 3,843 |
| Exact duplicates removed | 42 | 72 | 0 |
| Rejected records | 0 | 0 | 0 |
| Conflicting duplicate rejections | 0 | 0 | 0 |
| Clean readings with no values (NA) | 298 | 265 | 259 |
| Stations | 563 | 552 | 549 |
| Stations with conflicting details | 0 | 0 | 0 |
| Observed at (assumed IST) | 26 Dec 20:00 | 27 Dec 18:00 | 27 Dec 19:00 |
| Raw = clean + duplicates + rejected | PASS | PASS | PASS |

- No record was rejected, so there are no rejection reasons to list.
- The raw files contain 299, 270 and 259 NA records. The clean counts are lower in the first two files because some NA records were duplicates.
- Six or seven station names per file had extra spaces, which were removed. No two names became the same as a result.
- No station has different details in different snapshots.
- Removing duplicates does not bring back the records missing from the first two snapshots.

### Corrupted timestamp test

In a temporary copy of `aqi_140401.json`, one `last_update` value was changed to `27/12/2026 7pm`.

- One record was rejected: `last_update has an unexpected format: '27/12/2026 7pm'`.
- The rejection kept the full raw record and the source filename.
- The other 3,842 records were still cleaned, and the counts added up.
- The original file's SHA-256 hash did not change. The temporary copy was deleted.

### Automated tests

All 67 tests passed: 17 for ingestion, the 14 original transformation tests and 36 extra ones. The extra tests cover missing text fields, longitude, `NaN` and `Infinity`, every missing-value marker, all seven pollutant codes, spaces, missing or impossible timestamps, the measurement limit, empty snapshots, larger duplicate groups and station conflicts.

### How duplicates are handled

- Records are compared after cleaning, using every field and not only the measurements. The same reading with a different city or latitude is a conflict.
- If any copy in a group conflicts, every copy is rejected, including those that match each other.
- Invalid records are rejected before duplicates are compared. If one copy is invalid and another is valid, the valid one is kept. This is the original design, and a test records it.

### Remaining limitations

- **Units:** still unverified. The values must not be treated as concentrations.
- **Timezone:** IST is still an assumption.
- **Coordinates are rounded by the database:** 108-109 stations per snapshot have more than six decimal places, but the columns store six. The change is well under a metre. Step 5 must not compare raw and stored coordinates for exact equality.
- **Measurements with more than two decimals would also be rounded.** All values so far are whole numbers.
- **`Decimal` accepts underscores:** `"1_000"` is read as 1000. This has not appeared in the data.
- **Conflicts between files are not checked:** the transformation reads one file at a time. Step 5 must handle readings that already exist and stations whose details have changed.
- **`source_file` is the path as typed:** run the script from the project root with relative paths to keep it consistent.

## Step 5: Loading into PostgreSQL

Step 5 loads one snapshot at a time in a single transaction. Loading the same file again changes nothing.

- Create or update the tables: `python src/apply_schema.py`
- Load the newest snapshot: `python src/load.py`
- Load another file: `python src/load.py data/raw/2026-12-26/aqi_150922.json`
- Run all tests: `python -m pytest -v`. The database tests need Docker running. A skipped test is not a passed test.

### 1. An older fetch could overwrite a value that a newer fetch had confirmed

**Problem:** The same reading was fetched at 14:00 (average 23), 16:00 (still 23) and 15:00 (22), and loaded in that order. The stored value became 22, although the newest fetch said 23.

**Original error message:** None from the database. The new test failed with `AssertionError: assert Decimal('22.00') == 23`.

**Root cause (confirmed):** `UPSERT_READINGS` skips a reading whose values did not change, so its `fetched_at` stayed at 14:00. The 15:00 fetch then looked newer.

**Investigation:** Wrote a test for this sequence and ran it against the original code.

**Original code:** No statement recorded that a newer fetch had confirmed a value.

**Modified code:** A second statement runs straight after `UPSERT_READINGS`:

```sql
UPDATE fact_reading AS f
SET source_file = %(source_file)s,
    fetched_at = %(fetched_at)s
FROM stage_reading s
JOIN dim_station d ON d.station_name = s.station_name
JOIN dim_pollutant p ON p.code = s.pollutant_code
WHERE f.station_id = d.station_id
AND f.pollutant_id = p.pollutant_id
AND f.observed_at = s.observed_at
AND COALESCE(f.fetched_at, '-infinity') < %(fetched_at)s
```

**Solution:** `source_file` and `fetched_at` now name the newest snapshot that contained the current values. `loaded_at` still shows when the values were last written. The loader reports these rows as `readings_confirmed`. `UPSERT_READINGS` itself did not change.

**Reason for modification:** Without it, the rule "older data never overwrites newer data" was not always true.

**Trade-off:** The first snapshot that contained a value is no longer recorded once a newer one confirms it. Keeping both would need another column.

**Verification:** The test failed before and passes now. Loading the same file again still reports 0 inserted, 0 updated and 0 confirmed.

**Learning outcome:** "When did this value change?" and "when was it last confirmed?" are different questions.

**Status:** Resolved.

### 2. A `fetched_at` without a timezone was accepted

**Problem:** `2026-12-27T14:00:00` was accepted, although it does not say which timezone it means. No real snapshot is affected: all three include `+00:00`.

**Original error message:** None from Python. The new test failed with `DID NOT RAISE ValueError`.

**Root cause (confirmed):** `datetime.fromisoformat()` accepts text without a timezone. PostgreSQL would then assume the session's timezone.

**Investigation:** Tested missing, invalid, timezone-free, UTC and +05:30 values.

**Original code:**

```python
return data["records"], datetime.fromisoformat(data["fetched_at"])
```

**Modified code:**

```python
fetched_at = datetime.fromisoformat(data["fetched_at"])

if fetched_at.tzinfo is None:
    raise ValueError(f"fetched_at has no timezone: {data['fetched_at']}")

return data["records"], fetched_at
```

**Solution:** Such a file is refused. Missing and invalid values already raised an error.

**Reason for modification:** `fetched_at` decides which data wins, so it must not be ambiguous.

**Verification:** Six tests cover accepted and refused values.

**Learning outcome:** A time without a timezone does not identify one exact moment.

**Status:** Resolved.

### 3. The same file could have two names

**Problem:** Loading a file by its relative path and then by its full path stored its rejected records twice.

**Original error message:** None. A check in a temporary database found 2 stored rejections instead of 1.

**Root cause (confirmed):** The name was saved exactly as typed, and old rejections are deleted by that name.

**Investigation:** Loaded the same rejected record under both paths, before and after the change.

**Original code:** `source_file = path.as_posix()`

**Modified code:** `source_file = source_name(path)`. The new function returns the path from the project folder.

**Solution:** Every way of typing the path gives `data/raw/...`. Files outside the project keep their full path.

**Reason for modification:** Replacing rejections only works if a file always has the same name.

**Verification:** The check now finds 1 rejection. A test covers relative, full and `..` paths. Loading the newest snapshot by its full path changed nothing.

**Learning outcome:** An identifier needs one standard form.

**Status:** Resolved.

### 4. Tests would have been skipped when the password was wrong

**Problem:** The test fixture skipped the database tests after any connection error, including a wrong password or database name.

**Original error message:** `password authentication failed for user "aqi_user"` and `database "nope" does not exist`. Both are `psycopg.OperationalError`, the same type as `Connection refused`.

**Root cause (confirmed):** The fixture caught `OperationalError` and always skipped.

**Investigation:** Connected with a wrong password, a wrong database name and an unused port, set for one process only.

**Original code:**

```python
try:
    connection = psycopg.connect(get_conninfo())
except psycopg.OperationalError:
    pytest.skip("PostgreSQL is not running")
```

**Modified code:**

```python
try:
    socket.create_connection((os.environ["POSTGRES_HOST"],
                              int(os.environ["POSTGRES_PORT"])), timeout=5).close()
except OSError:
    pytest.skip("PostgreSQL is not running")

connection = psycopg.connect(get_conninfo())
```

**Solution:** The tests are skipped only if nothing is listening on the port. The tests also share one connection now, because each new one took about 2 seconds. Every test still rolls back.

**Reason for modification:** A configuration mistake must not look like a harmless skip.

**Verification:** With an unused port, 23 tests are skipped. With a wrong password, the same 23 report errors.

**Learning outcome:** Catch the narrowest error that matches the situation you mean.

**Status:** Resolved. A wrong host or port still looks like a stopped server, so check for skipped tests.

### Migration results

- `002_load_lineage.sql` added `fact_reading.source_file`, `fact_reading.fetched_at` and `dim_station.last_seen_at`.
- Running `apply_schema.py` twice gave the same result. All constraints, seven pollutants and `unverified` units remain.
- `apply_schema.py` prints `Applied ...` before the transaction commits. In a test with a broken fourth file, three files were reported as applied, but all of them were rolled back. Trust the output only if it ends with `Schema applied`.

### Loading results

The database started with 0 stations, 7 pollutants, 0 readings and 0 rejected records.

| Metric | 2026-12-26 `aqi_150922` | 2026-12-27 `aqi_135713` | 2026-12-27 `aqi_140401` |
|---|---:|---:|---:|
| Raw records | 3,941 | 3,864 | 3,843 |
| Clean readings | 3,899 | 3,792 | 3,843 |
| Exact duplicates skipped | 42 | 72 | 0 |
| New stations | 563 | 4 | 0 |
| Updated stations | 0 | 548 | 549 |
| Inserted readings | 3,899 | 3,792 | 3,843 |
| Updated, confirmed or unchanged readings | 0 | 0 | 0 |
| Rejected records | 0 | 0 | 0 |
| Total stations afterwards | 563 | 567 | 567 |
| Total readings afterwards | 3,899 | 7,691 | 11,534 |

- Clean readings = inserted + updated + confirmed + unchanged.
- "Updated stations" includes stations where only `last_seen_at` moved forward. That is the case for all of these.
- All 11,534 stored readings match their source files in every field, after rounding to the column sizes. 822 have no values, and there are 3 different hours.

### Loading the same files again

| Reload | Inserted | Updated | Confirmed | Unchanged | Stations updated |
|---|---:|---:|---:|---:|---:|
| Newest | 0 | 0 | 0 | 3,843 | 0 |
| Oldest | 0 | 0 | 0 | 3,899 | 0 |
| Intermediate | 0 | 0 | 0 | 3,792 | 0 |

Checksums of every row in `dim_station` and `fact_reading` were identical before and after.

### Rollback test

In a temporary database, a load updated one reading, added a station and a reading, and replaced a rejected record. `RuntimeError("test")` was raised just before the staging table was dropped. All of these changes were visible inside the transaction. Afterwards, every row was back to its previous content and no staging table was left. The error was injected from a test script, so `src/load.py` was never changed for it. The temporary database was deleted.

The ID sequences did move forward (stations 1 to 3, readings 1 to 3, rejections 1 to 2). PostgreSQL does not roll sequences back, so gaps in ID numbers are normal.

### Automated tests

All 97 tests passed and none were skipped: 17 for ingestion, 50 for transformation and 30 for loading (7 original and 23 extra). They were also run after the real data was loaded, and did not change it.

### Remaining limitations

- **Carried forward:** units are unverified, IST is an assumption, and the first two snapshots are missing records.
- **Equal `fetched_at`:** if two different files have the same `fetched_at`, the one loaded last wins. This is deliberate: it lets a file be reloaded after a cleaning rule is fixed.
- **Rejected records are replaced on every load.** The contents stay the same, but `rejected_id` and `rejected_at` change.
- **"Unchanged" includes ignored readings:** an older fetch with different values is counted as unchanged.
- **A newer snapshot with missing coordinates would clear the stored ones.** This has not happened so far.
- **Load one file at a time.** Two loads at once could deadlock, in which case PostgreSQL cancels one and rolls it back. Loading the same file twice at once could store its rejected records twice. This comes from reviewing the code and was not tested.
- **ID numbers have gaps:** a reload uses up sequence numbers even when it inserts nothing.
- **`xmax = 0`** is a PostgreSQL detail used to tell inserts from updates. It works in version 16 but is not standard SQL.
