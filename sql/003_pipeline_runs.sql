-- Step 7: one row per pipeline run, so every run can be checked later. Safe to run more than once.

CREATE TABLE IF NOT EXISTS pipeline_run (
    run_id           BIGSERIAL PRIMARY KEY,
    run_mode         TEXT NOT NULL CHECK (run_mode IN ('manual', 'scheduled', 'file')),
    status           TEXT NOT NULL
        CHECK (status IN ('running', 'succeeded', 'failed', 'skipped', 'abandoned')),
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    source_file      TEXT,
    fetched_at       TIMESTAMPTZ,
    raw_records      INTEGER,
    clean_readings   INTEGER,
    exact_duplicates INTEGER,
    rejected         INTEGER,
    stations         INTEGER,
    load_counts      JSONB,
    warning          TEXT,
    error            TEXT,
    CONSTRAINT ck_finished_when_done CHECK ((status = 'running') = (finished_at IS NULL))
);

CREATE INDEX IF NOT EXISTS ix_pipeline_run_started ON pipeline_run (started_at DESC);
