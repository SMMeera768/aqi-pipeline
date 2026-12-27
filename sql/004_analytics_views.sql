-- Step 8: views for analysis. Safe to run more than once.
-- Values keep the source's unverified units: no AQI categories or unit conversions here.

-- One readable row per reading: names instead of ids, and the time in IST.
CREATE OR REPLACE VIEW v_reading AS
SELECT f.reading_id,
       d.station_id,
       d.station_name,
       d.city,
       d.state,
       p.code AS pollutant,
       p.unit,
       f.observed_at,
       f.observed_at AT TIME ZONE 'Asia/Kolkata' AS observed_at_ist,
       f.min_value,
       f.max_value,
       f.avg_value,
       f.avg_value IS NOT NULL AS has_value,
       f.source_file,
       f.fetched_at
FROM fact_reading f
JOIN dim_station d USING (station_id)
JOIN dim_pollutant p USING (pollutant_id);

-- The newest reading for every station and pollutant, even if that reading is NA.
CREATE OR REPLACE VIEW v_latest_reading AS
SELECT DISTINCT ON (station_id, pollutant) *
FROM v_reading
ORDER BY station_id, pollutant, observed_at DESC;

-- Each city, pollutant and hour: how many readings, and the mean of the stations' averages.
CREATE OR REPLACE VIEW v_city_hourly AS
SELECT city,
       state,
       pollutant,
       observed_at,
       COUNT(*) AS readings,
       COUNT(avg_value) AS readings_with_value,
       ROUND(AVG(avg_value), 2) AS mean_avg_value,
       MAX(max_value) AS highest_max_value
FROM v_reading
GROUP BY city, state, pollutant, observed_at;

-- Data quality for each hour: coverage and the share of NA readings.
CREATE OR REPLACE VIEW v_hourly_quality AS
SELECT observed_at,
       COUNT(DISTINCT station_id) AS stations,
       COUNT(*) AS readings,
       COUNT(*) FILTER (WHERE avg_value IS NULL) AS readings_missing,
       ROUND(100.0 * COUNT(*) FILTER (WHERE avg_value IS NULL) / COUNT(*), 1) AS pct_missing
FROM fact_reading
GROUP BY observed_at;

-- Daily summary per station and pollutant, by Indian calendar day. Stored, so refresh it after loads.
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_station_daily AS
SELECT d.station_id,
       d.station_name,
       d.city,
       d.state,
       p.code AS pollutant,
       (f.observed_at AT TIME ZONE 'Asia/Kolkata')::date AS day_ist,
       COUNT(*) AS hours_reported,
       COUNT(f.avg_value) AS hours_with_value,
       MIN(f.min_value) AS day_min,
       MAX(f.max_value) AS day_max,
       ROUND(AVG(f.avg_value), 2) AS day_mean
FROM fact_reading f
JOIN dim_station d USING (station_id)
JOIN dim_pollutant p USING (pollutant_id)
GROUP BY d.station_id, d.station_name, d.city, d.state, p.code, day_ist
WITH DATA;

-- Needed for REFRESH ... CONCURRENTLY, and makes lookups by station and day fast.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_station_daily
    ON mv_station_daily (station_id, pollutant, day_ist);
