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

## Step 7: Pipeline run history

**Status: complete. Built and tested without AWS. Step 6 is still open.**

- Run everything (API, raw file, clean, load): `python src/run_pipeline.py`
- Load an existing snapshot instead: `python src/run_pipeline.py --file <path>`
- Exit codes: 0 success, 1 failure, 2 skipped because another run was active.
- Every run adds one row to `pipeline_run`. Times below are in UTC.

The first seven tests from the guide passed on the original code. Problems 1 to 6 were confirmed with failing tests or a direct check before they were fixed. Problem 7 was found by reading the code.

### 1. Errors could reveal secrets

- **Expected:** An error can be stored and printed without revealing the API key or database password.
- **Observed:** The original code stored and printed the full error text, and Python's traceback repeated it.
- **Sanitized error:** `RuntimeError: HTTP 500 for https://.../x?api-key=[fake key]`
- **Reproduction:** Made the loader raise an error containing fake secrets.
- **Root cause:** `str(error)` was used without checking it.
- **Solution:** `redact()` removes the two secret values, any `api-key=` or `password=` value, and web addresses. The command line prints a redacted traceback.
- **Regression test:** `test_secrets_are_never_recorded_or_printed`, `test_ingest_failure_does_not_reveal_the_key`
- **Result:** Fixed.
- **Remaining limitation:** Only these two secrets are known by value. Any new secret must be added to `SECRETS`.

#### The real database password was exposed

- **What happened:** While this test was being written, a failing version printed the real local PostgreSQL password in the AI assistant's session. It was never in a project file, and the database only accepts connections from this computer.
- **Cause:** The test put the real password into an error message, and a failing test prints its errors.
- **Remediation (2026-12-28):** The password was changed with `\password` in `psql`, and then in `.env`. The database and its volume were kept.
- **A false start:** After the first attempt, PostgreSQL and `.env` both still had the old password. `check_db.py` still connected, because it only shows that the two match.
- **Verification:** The new password is accepted, the old one is rejected, and neither is in any file that Git tracks or could add.
- **Prevention:** The test now uses a fake password.
- **Lesson:** `POSTGRES_PASSWORD` sets the password only when the volume is first created. Changing `.env` later does not change it in PostgreSQL. To prove a change worked, check that the old password fails.

### 2. A password containing a space broke the connection and leaked

- **Expected:** Any password works.
- **Observed:** With `fake part2` as the password, the connection failed and the error contained `part2`.
- **Exact error:** `ProgrammingError: missing "=" after "part2" in connection info string`
- **Reproduction:** Connected with that password. The current real password is not affected.
- **Root cause:** `get_conninfo()` joined the settings without escaping them.
- **Solution:** It now uses psycopg's `make_conninfo()`.
- **Regression test:** `test_password_with_spaces_and_quotes_is_escaped`
- **Result:** Fixed. All existing tests still pass.
- **Remaining limitation:** None known.

### 3. A failed download did not say why

- **Expected:** The history shows the reason, such as HTTP 403 or a timeout.
- **Observed:** Every failure was recorded as `ingest.py failed with exit code 1`.
- **Reproduction:** Replaced `ingest.py` with small scripts that fail in different ways.
- **Root cause:** The output of `ingest.py` was captured and then ignored.
- **Solution:** The last line of its error output, which is the error itself, is redacted and recorded.
- **Regression test:** `test_the_reason_ingest_failed_is_recorded`
- **Result:** Fixed. A real request with a dummy key recorded `API request failed: HTTP 403`.
- **Remaining limitation:** Earlier log lines, such as retry attempts, are not kept.

### 4. A failed run could show counts for data that was never saved

- **Expected:** Counts describe saved data only.
- **Observed:** When the connection was cut just before the commit, the run was `failed` with `readings_inserted: 1`, but the table was empty.
- **Exact error:** `AdminShutdown: terminating connection due to administrator command`
- **Reproduction:** Ended the loading connection between the load and the commit.
- **Root cause:** The counts were stored inside the `with` block. The commit happens when the block ends.
- **Solution:** The counts are stored after the block.
- **Regression test:** `test_counts_are_not_recorded_if_the_commit_fails`
- **Result:** Fixed.
- **Remaining limitation:** See problem 5.

### 5. A run could be recorded as failed after its data was saved

- **Expected:** `failed` means nothing was loaded.
- **Observed:** An error in the coverage check left the readings in the database and the run marked `failed`.
- **Reproduction:** Made `coverage_warning()` raise an error.
- **Root cause:** The check ran after the commit.
- **Solution:** The check now runs before the load. If recording the success itself fails, the error says that the data was loaded.
- **Regression test:** `test_coverage_check_that_fails_does_not_leave_loaded_data`, `test_failure_to_record_success_says_the_data_was_loaded`
- **Result:** Fixed, except for one small gap.
- **Remaining limitation:** The data and the run row are committed on two connections. If the process stops between those commits, the data is saved but the run later becomes `abandoned`. Loading the file again is safe and shows what was saved.

### 6. A raw snapshot could be replaced or left half-written

- **Expected:** Raw files are never replaced, and a file under its final name is complete.
- **Observed:** Two saves in the same second replaced the first file. A save that was interrupted left a partial `.json` file.
- **Reproduction:** Fixed the clock at one second, and stopped a write after 10 characters. Both used temporary folders.
- **Root cause:** `save_raw()` wrote directly to the final name.
- **Solution:** It writes a uniquely named `.part` file, then publishes it with `os.link`, as in Step 6. An existing file causes `FileExistsError`.
- **Regression test:** `test_a_saved_snapshot_is_never_replaced`, `test_an_interrupted_save_leaves_nothing_behind`
- **Result:** Fixed.
- **Remaining limitation:** Needs a file system with hard links, such as NTFS or ext4.

### 7. The guide's test fixture could leave a database behind

- **Expected:** Every throwaway database is dropped, and tests are skipped only when PostgreSQL is not running.
- **Observed (from reading the code):** `DROP DATABASE` came after `yield` without `try/finally`, so a failed migration would skip it. Any connection error without the word "password" caused a skip.
- **Solution:** The fixture uses `try/finally`, checks the port first like the Step 5 tests, and lets every other error fail the test. It drops only the name it created.
- **Regression test:** `test_throwaway_database_is_dropped_when_a_migration_fails`
- **Result:** The new fixture passes. The guide's version was not run with a broken migration.
- **Found on the way:** The first version of this test compared all databases, so it failed once when two test runs overlapped. It now checks only the database it created.
- **Remaining limitation:** The tests need a user with the `CREATEDB` permission. `aqi_user` already has it. If the test process is killed, a database named `aqi_test_...` can remain.

### Added: retry on HTTP 429 (planned in Step 2)

HTTP 429 means "too many requests". It used to fail at once.

| API answer | What `fetch_page()` does |
|---|---|
| 429 with `Retry-After` of 60 seconds or less, as a number or a date | Waits that long, then tries again |
| 429 without a usable `Retry-After` | Uses the normal waits of 2 and 4 seconds |
| 429 asking for more than 60 seconds | Fails at once and says how long the API asked for |
| 429 three times | Gives up |
| 400, 401, 403, 404 and other 4xx | Fails at once, as before |

Tested only with simulated answers. The older test that expected 429 to fail at once now checks 422 instead, because the behaviour changed on purpose.

### How runs behave

- **One at a time:** `pg_try_advisory_lock(72026)` belongs to the tracking connection and is released when that connection closes, even after a crash. The lock applies to one database only.
- **Only `run_pipeline.py` uses the lock.** Running `ingest.py`, `load.py` or `backfill.py` directly is not blocked. If another `ingest.py` saves a file at the same time, the run stops with "expected 1 new snapshot, found 2".
- **Coverage warning:** exactly 80% gives no warning; below 80% does. It never stops a load. The baseline is the last successful run, including `--file` runs, so an old file or a low run becomes the next baseline. After a lasting drop, only the first run warns.
- **`--file` with `--mode scheduled`** is recorded as `file`.
- **A typing mistake on the command line** also exits with 2, because that is Python's standard code for wrong arguments. No row is added.
- **If PostgreSQL is not reachable,** nothing can be recorded. The command prints the error and exits with 1.

### Interruption test (throwaway database, stand-in for `ingest.py`)

| Test | `ingest.py` process | Lock | Row |
|---|---|---|---|
| Real Ctrl+C | Stopped | Released | `running`, then `abandoned` by the next run |
| Process killed by force | **Kept running until it finished** | Released | `running`, then `abandoned` by the next run |

The first Ctrl+C attempt was not valid: the signal never arrived because the test session ignores Ctrl+C. The table shows the corrected test. After a forced kill, a real `ingest.py` could still save a complete snapshot that no run has loaded. Load it with `--file`.

### Four ways a run can stop

| What happens | Data | Run row | `ingest.py` process |
|---|---|---|---|
| Ctrl+C | Anything not yet committed is rolled back | Stays `running`; the next run marks it `abandoned` | Stopped in the test |
| Parent process killed by force | Anything not yet committed is rolled back | Same as Ctrl+C | **Not stopped.** It can finish and save a snapshot |
| Error before the data is committed | Rolled back, nothing saved | `failed`, with no load counts | Already finished, or it caused the error |
| Error after the data is committed | **Saved** | Stays `running`, then `abandoned`; the error says the data was loaded | Already finished |

So `abandoned` does not prove that nothing was saved. To find out, load the same file again: readings that were already saved are not inserted a second time. Ctrl+C and the forced kill were tested during the download, not during the load.

### Real runs (2026-12-27 UTC)

| Run | What | Result |
|---|---|---|
| 1 | `--file data/raw/2026-12-27/aqi_140401.json` | 3,843 unchanged, nothing inserted, 549 stations |
| 2 | Live API | 3,822 inserted, 546 stations, no warning |
| 3 | Dummy API key, set for that process only | `failed`, exit code 1, HTTP 403 |
| 4 | Lock held by another connection | `skipped`, exit code 2 |

Runs 3 and 4 changed no readings, stations or files. No abandoned row was created in the real database.

The live run saved `data/raw/2026-12-27/aqi_212153.json`: 1,404,847 bytes, SHA-256 `e4435d7bb1ff4548e54564aed27f2f8be8362361da19553c64a17a1ca04810c1`, fetched 21:21:53. All 3,822 records were clean, with 0 duplicates and 0 rejected. They cover one hour, 20:30 UTC (02:00 IST), and 292 have no measurement. 546 stations had their last-seen time updated.

### History queries

Last 10 runs. `finished_at - started_at` gives the duration, and `->>` reads one value from the JSON counts as text. Failed and skipped runs have no counts because they loaded nothing.

```text
 run_id | run_mode |  status   |       started       |      took       |             source_file             | clean | stations | inserted | error
--------+----------+-----------+---------------------+-----------------+-------------------------------------+-------+----------+----------+-------
      4 | file     | skipped   | 2026-12-27 21:22:34 | 00:00:00        |                                     |       |          |          | another run was in progress
      3 | manual   | failed    | 2026-12-27 21:22:21 | 00:00:01.483566 |                                     |       |          |          | RuntimeError: ingest.py failed with exit code 1: RuntimeError: API request failed: HTTP 403
      2 | manual   | succeeded | 2026-12-27 21:21:39 | 00:00:17.604902 | data/raw/2026-12-27/aqi_212153.json |  3822 |      546 | 3822     |
      1 | file     | succeeded | 2026-12-27 21:20:44 | 00:00:02.380348 | data/raw/2026-12-27/aqi_140401.json |  3843 |      549 | 0        |
```

The empty `warning` column is left out here.

Coverage compared with the previous successful run. `LAG()` reads the row before; the first row has none. `run_id` was added to its order in case two runs start at the same moment.

```text
 run_id | stations | change_vs_previous
--------+----------+--------------------
      1 |      549 |
      2 |      546 |                 -3
```

How many runs ended each way:

```text
  status   | runs |       latest
-----------+------+---------------------
 failed    |    1 | 2026-12-27 21:22:21
 skipped   |    1 | 2026-12-27 21:22:34
 succeeded |    2 | 2026-12-27 21:21:39
```

### Final checks

- **Tests:** 185 passed, 0 failed, 0 skipped, plus 17 subtests: 26 ingestion, 50 transformation, 30 loading, 36 storage (Step 6) and 43 pipeline runs.
- **Migration:** applied twice with no errors. There are now five tables.
- **Database:** 567 stations, 7 pollutants (units still `unverified`), 15,356 readings, 0 rejected, 1,114 readings without measurements, 4 observation times.
- **Integrity:** no duplicate keys, orphans, missing lineage, wrong value order or test data. The 11,534 earlier readings are identical to before.
- **Files:** the three earlier snapshots have the same checksums. No throwaway database or test process was left.
- **After the password change:** all tests and checks were repeated with the same results.

## Step 8: Analytics SQL and views

**Status: complete.** No errors were found in the guide's code. The points below are about reading the results correctly.

- Create or update the views: `python src/apply_schema.py`
- Refresh the daily summary after new data is loaded: `python src/refresh_views.py`
- Run the analysis queries (PowerShell): `Get-Content queries\analytics.sql | docker exec -i aqi_postgres psql -U aqi_user -d aqi`

Values are still in the source's unverified units. They can be compared with each other, but they are not concentrations and must not be turned into AQI categories.

### 1. The daily summary is out of date after every load

- **Why:** `mv_station_daily` is a stored result. `run_pipeline.py` does not refresh it.
- **What to do:** Run `refresh_views.py` after each load. The other four views are always current.
- **Test:** `test_daily_view_changes_only_after_refresh`

### 2. "Latest reading" can be old

- **Observed:** `v_latest_reading` has 3,966 rows, and 144 of them are not from the latest hour. They belong to 21 stations that did not report in it. For 12 of those, the newest reading is from 26 December, 30 hours earlier.
- **Why:** The view keeps the newest reading of each station and pollutant, whenever it was.
- **What to do:** Check `observed_at_ist`, or filter on the latest hour as queries 1, 2, 4 and 5 do.

### 3. A daily mean covers only one or two hours

- **Observed:** The data has 4 hours: one on 26 December, two on 27 December and one on 28 December.
- **What to do:** Read `day_mean` together with `hours_with_value`. The days cannot be compared fairly until the pipeline runs every hour.

### 4. "Change since previous" is not always an hourly change

- **Why:** `LAG` uses the previous row, however old it is. Here the gaps are 22 hours, 1 hour and 7 hours.
- **What to do:** Look at the times of both rows.

### 5. Coimbatore has no particulate values

- **Observed:** Its only station, SIDCO Kurichi, reported NA for PM2.5, PM10 and CO in all four hours, so those values are empty and not zero.

### Change to the guide's test fixture

The tests reuse `throwaway_database()` from Step 7 instead of the simpler copy in the guide. Two tests were added: the latest view shows NA instead of an older value, and all seven queries run in read-only mode.

### Results (2026-12-28)

- **Views:** the migration ran twice without errors. The refresh gave 11,585 rows both times.
- **Independent check:** the numbers in queries 5 and 6, and the row count of the daily summary, were recalculated from the four raw files without using the database. They match.
- **Tests:** 193 passed, 0 failed, 0 skipped, plus 17 subtests. Eight are new.
- **Existing data:** unchanged.

Query 3, Coimbatore over time:

```text
           station_name            | pollutant |   observed_at_ist   | avg_value | change_since_previous
-----------------------------------+-----------+---------------------+-----------+-----------------------
 SIDCO Kurichi, Coimbatore - TNPCB | CO        | 2026-12-26 20:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | CO        | 2026-12-27 18:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | CO        | 2026-12-27 19:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | CO        | 2026-12-28 02:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | NH3       | 2026-12-26 20:00:00 |      1.00 |
 SIDCO Kurichi, Coimbatore - TNPCB | NH3       | 2026-12-27 18:00:00 |      1.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | NH3       | 2026-12-27 19:00:00 |      1.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | NH3       | 2026-12-28 02:00:00 |      2.00 |                  1.00
 SIDCO Kurichi, Coimbatore - TNPCB | NO2       | 2026-12-26 20:00:00 |     23.00 |
 SIDCO Kurichi, Coimbatore - TNPCB | NO2       | 2026-12-27 18:00:00 |     23.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | NO2       | 2026-12-27 19:00:00 |     23.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | NO2       | 2026-12-28 02:00:00 |     21.00 |                 -2.00
 SIDCO Kurichi, Coimbatore - TNPCB | OZONE     | 2026-12-26 20:00:00 |     20.00 |
 SIDCO Kurichi, Coimbatore - TNPCB | OZONE     | 2026-12-27 18:00:00 |     20.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | OZONE     | 2026-12-27 19:00:00 |     20.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | OZONE     | 2026-12-28 02:00:00 |     20.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | PM10      | 2026-12-26 20:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM10      | 2026-12-27 18:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM10      | 2026-12-27 19:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM10      | 2026-12-28 02:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM2.5     | 2026-12-26 20:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM2.5     | 2026-12-27 18:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM2.5     | 2026-12-27 19:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | PM2.5     | 2026-12-28 02:00:00 |           |
 SIDCO Kurichi, Coimbatore - TNPCB | SO2       | 2026-12-26 20:00:00 |     14.00 |
 SIDCO Kurichi, Coimbatore - TNPCB | SO2       | 2026-12-27 18:00:00 |     15.00 |                  1.00
 SIDCO Kurichi, Coimbatore - TNPCB | SO2       | 2026-12-27 19:00:00 |     15.00 |                  0.00
 SIDCO Kurichi, Coimbatore - TNPCB | SO2       | 2026-12-28 02:00:00 |     15.00 |                  0.00
(28 rows)
```

Query 5, mean and median in the latest hour:

```text
 pollutant | stations_with_value | mean_value | median_value | max_value
-----------+---------------------+------------+--------------+-----------
 CO        |                 519 |       54.2 |           50 |    173.00
 NH3       |                 466 |        6.7 |            5 |     37.00
 NO2       |                 518 |       31.5 |           27 |    199.00
 OZONE     |                 512 |       20.6 |           15 |    146.00
 PM10      |                 515 |      131.9 |          120 |    363.00
 PM2.5     |                 509 |      156.5 |          135 |    420.00
 SO2       |                 491 |       16.0 |           11 |    105.00
(7 rows)
```

Query 6, coverage for every hour loaded:

```text
      hour_ist       | stations | readings | readings_missing | pct_missing
---------------------+----------+----------+------------------+-------------
 2026-12-26 20:00:00 |      563 |     3899 |              298 |         7.6
 2026-12-27 18:00:00 |      552 |     3792 |              265 |         7.0
 2026-12-27 19:00:00 |      549 |     3843 |              259 |         6.7
 2026-12-28 02:00:00 |      546 |     3822 |              292 |         7.6
(4 rows)
```

## Step 9: Indexes and query performance

**Status: complete in the cloud workspace; to be confirmed on the laptop.** The code was built and measured in Claude's cloud workspace (PostgreSQL 16) on a copy of this project, because the Linux workspace on the laptop could not start (it needs up to 17 GB of free disk).

- Build the benchmark database: `python src/make_bench_db.py` (30 days, about 470 MB) or `python src/make_bench_db.py --days 7` for less disk
- Time the queries: `python src/benchmark.py before`, apply `005_indexes.sql` to `aqi_bench`, then `python src/benchmark.py after`
- Delete it afterwards: `docker exec aqi_postgres dropdb -U aqi_user aqi_bench`

### Results (2,775,850 generated readings, median of 5 runs)

| Query | Before | After | Plan after |
| --- | --- | --- | --- |
| Latest hour, top 10 PM2.5 | 222.54 ms | 0.55 ms (405x) | Index scan on `ix_fact_observed_pollutant` |
| Data quality, last 24 hours | 445.84 ms | 44.04 ms (10x) | Index scan on `ix_fact_observed_pollutant` |
| Coimbatore history | 319.58 ms | 258.54 ms (same) | Seq scan on `fact_reading` |
| One station's latest readings | 7.71 ms | 8.08 ms (same) | Already used `uq_reading` |
| Rejections for one file | 1.06 ms | 0.07 ms (15x) | Index scan on `ix_rejected_source_file` |

Index sizes on the benchmark database: `uq_reading` 112 MB, `fact_reading_pkey` 59 MB, `ix_fact_observed_pollutant` 20 MB, `rejected_reading_pkey` 456 kB, `ix_rejected_source_file` 168 kB.

### 1. The planner ignored a useful index for Coimbatore

- **Observed:** with `random_page_cost = 4` (the default), the Coimbatore query read the whole table: 276.7 ms. With `random_page_cost = 1.1`, PostgreSQL chose a bitmap scan on its own: 98.3 ms.
- **Why:** Coimbatore's rows are spread across the whole table, because data arrives hour by hour. The default cost assumes a spinning disk, where jumping between rows is expensive.
- **Fix:** none in code. The setting is documented; making it permanent (`ALTER DATABASE aqi SET random_page_cost = 1.1;`) is left as a decision for the laptop.

### 2. Parameters can't be sent with several statements at once

- **Observed:** filling the benchmark database with `%(days)s` parameters failed, because psycopg sends parameterised SQL one statement at a time.
- **Fix:** `fill_sql(stations, days)` builds the SQL text with `int()` around both values, so only whole numbers can be placed in it.
- **Test:** `test_benchmark_data_obeys_the_real_constraints`

### 3. Low disk space on the laptop

- **Observed:** the laptop could not start a 17 GB workspace. The default benchmark database needs about 470 MB.
- **Fix:** added `--days` to `make_bench_db.py`; 7 days uses about a quarter of the space.

### 4. A random value per row needs a correlated subquery

- **Why:** without `WHERE s.station_id > 0` inside the `LATERAL` subquery, PostgreSQL may compute `random()` once and give every reading the same value.
- **Test:** `test_benchmark_data_obeys_the_real_constraints` also checks that the generated data passes every Step 3 constraint.

### Tests

6 new tests in `tests/test_indexes.py`, using `throwaway_database()` from Step 7. Full suite: 199 passed, 17 subtests passed.

## Step 11: Tests and CI

**Status: CI file written and simulated.** The project is on GitHub since 2026-12-28, and every push to `master` starts a CI run. The first run passed (commit `29b53cd`), and the README has a badge that shows the latest result.

- Check code: `ruff check src tests`
- CI file: `.github/workflows/ci.yml` runs `ruff` and `pytest` against a PostgreSQL 16 service container on every push to `master` and every pull request.

### 1. Choosing lint rules

- **Observed:** `ruff` with a broad rule set reported 47 findings, 25 of them long lines.
- **Decision:** `ruff.toml` selects E, W, F, I and B with a 110-character limit. With those rules, 9 findings remained: 6 were fixed automatically (3 missing final newlines, import order in 3 files), 1 was a real unused loop variable in a new test, and the rest disappeared once `src` and `tests` were marked as the project's own code.
- **Changed by the fixes:** `src/check_db.py`, `src/explore_raw.py`, `src/ingest.py`, `tests/test_load.py`, `tests/test_transform.py`. Only formatting and import order; the full suite still passed.

### 2. Step 6 changes are mixed into `requirements.txt`

- **Why:** `boto3` and `moto` (Step 6, uncommitted) are in the working copy of `requirements.txt`.
- **Fix:** new tools go in separate files, so `requirements.txt` stays out of this commit: `requirements-dev.txt` (`ruff`) and `requirements-dashboard.txt` (`streamlit`).

### 3. CI must work without `.env` and without Step 6

- **Simulated:** a copy with only committed files, no `.env`, the CI's environment variables and a fresh database: `ruff` clean, schema applied, 169 passed, 17 subtests passed.

## Step 12: Dashboard and README

**Status: complete in the cloud workspace; to be confirmed on the laptop.**

- Run: `pip install -r requirements-dashboard.txt`, then `streamlit run src/dashboard.py`
- `src/dashboard_data.py` holds the queries; `src/dashboard.py` is the page.
- `README.md` describes the project, its results, how to run it and its limits.

### 1. Coimbatore has no PM2.5, PM10 or CO values

- **Why:** its only station reported NA for those in all four hours.
- **Fix:** the page opens on Coimbatore with NO2, which has values, and shows a clear message instead of an empty chart when a city has only NA for a pollutant.
- **Test:** `test_city_with_only_na_says_so_instead_of_an_empty_chart`

### 2. The dashboard must never change data

- **Fix:** every dashboard connection is opened with `default_transaction_read_only=on`.
- **Test:** `test_dashboard_connection_cannot_change_data` (a `DELETE` fails with `ReadOnlySqlTransaction`).

### 3. A Streamlit option is being removed

- **Observed:** Streamlit 1.69 warned that `use_container_width` will be removed.
- **Fix:** tables use `width="stretch"`.

### Results

On the four real snapshots: latest hour 28 Dec 2026, 02:00 IST; 546 stations reporting; 7.6% of readings NA; last run succeeded. 6 new tests in `tests/test_dashboard.py` run the page headless with Streamlit's `AppTest`. Full suite: 205 passed, 17 subtests passed; without the Step 6 files: 169 passed.

### Not done

- A screenshot of the dashboard and of the idempotent reload, for the README.
