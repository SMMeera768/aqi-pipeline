-- Step 9: indexes chosen from measured queries (see benchmark.py). Safe to run more than once.

-- "Latest hour" and "last 24 hours": finds MAX(observed_at) and one hour's rows without reading
-- the whole table. pollutant_id second, so "this hour, this pollutant" is narrowed further.
CREATE INDEX IF NOT EXISTS ix_fact_observed_pollutant
    ON fact_reading (observed_at, pollutant_id);

-- The loader deletes a file's old rejections on every run (Step 5).
CREATE INDEX IF NOT EXISTS ix_rejected_source_file
    ON rejected_reading (source_file);

-- Refresh the planner's statistics so it knows the new indexes are worth using.
ANALYZE fact_reading;
ANALYZE rejected_reading;
