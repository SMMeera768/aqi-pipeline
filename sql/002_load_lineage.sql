-- Step 5: columns that make loads traceable and safe to repeat. Safe to run
-- more than once.

ALTER TABLE fact_reading ADD COLUMN IF NOT EXISTS source_file TEXT;

ALTER TABLE fact_reading ADD COLUMN IF NOT EXISTS fetched_at  TIMESTAMPTZ;

ALTER TABLE dim_station  ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ;
