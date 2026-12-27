-- Tables for the AQI pipeline. Safe to run more than once.

CREATE TABLE IF NOT EXISTS dim_station (
    station_id   SERIAL PRIMARY KEY,
    station_name TEXT NOT NULL UNIQUE,
    city         TEXT NOT NULL,
    state        TEXT NOT NULL,
    country      TEXT NOT NULL DEFAULT 'India',
    latitude     NUMERIC(9, 6) CHECK (latitude BETWEEN -90 AND 90),
    longitude    NUMERIC(9, 6) CHECK (longitude BETWEEN -180 AND 180),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dim_pollutant (
    pollutant_id SERIAL PRIMARY KEY,
    code         TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    unit         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fact_reading (
    reading_id   BIGSERIAL PRIMARY KEY,
    station_id   INTEGER NOT NULL REFERENCES dim_station (station_id),
    pollutant_id INTEGER NOT NULL REFERENCES dim_pollutant (pollutant_id),
    observed_at  TIMESTAMPTZ NOT NULL, -- from last_update, assumed IST (see PROBLEMS.md)
    min_value    NUMERIC(10, 2) CHECK (min_value >= 0),
    max_value    NUMERIC(10, 2) CHECK (max_value >= 0),
    avg_value    NUMERIC(10, 2) CHECK (avg_value >= 0),
    loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT uq_reading UNIQUE (station_id, pollutant_id, observed_at),
    CONSTRAINT ck_min_le_max CHECK (min_value <= max_value),
    CONSTRAINT ck_avg_in_range CHECK (avg_value BETWEEN min_value AND max_value)
);

CREATE TABLE IF NOT EXISTS rejected_reading (
    rejected_id BIGSERIAL PRIMARY KEY,
    raw_record  JSONB NOT NULL,
    reason      TEXT NOT NULL,
    source_file TEXT,
    rejected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- Units are 'unverified' on purpose. The concentration units first used here
-- (ug/m3, mg/m3) were provisional. The evidence suggests the API returns AQI
-- sub-indices, but no official source confirms it. Do not use these values as
-- pollutant concentrations until the unit is verified. See PROBLEMS.md.

INSERT INTO dim_pollutant (code, name, unit) VALUES
    ('PM2.5', 'Fine particulate matter',   'unverified'),
    ('PM10',  'Coarse particulate matter', 'unverified'),
    ('NO2',   'Nitrogen dioxide',         'unverified'),
    ('SO2',   'Sulphur dioxide',          'unverified'),
    ('CO',    'Carbon monoxide',          'unverified'),
    ('OZONE', 'Ozone',                    'unverified'),
    ('NH3',   'Ammonia',                  'unverified')
ON CONFLICT (code) DO NOTHING;