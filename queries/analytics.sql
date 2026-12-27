-- Step 8: analysis queries. Run them in psql; they read only, never change data.
-- Values are in the source's unverified units: compare them, but don't call them concentrations.

-- 1. Highest PM2.5 values in the latest hour
SELECT station_name, city, state, avg_value, observed_at_ist
FROM v_reading
WHERE pollutant = 'PM2.5'
  AND observed_at = (SELECT MAX(observed_at) FROM fact_reading)
  AND avg_value IS NOT NULL
ORDER BY avg_value DESC
LIMIT 10;

-- 2. Each state's highest PM10 station in the latest hour (ties share a rank)
WITH ranked AS (
    SELECT state, station_name, avg_value,
           RANK() OVER (PARTITION BY state ORDER BY avg_value DESC) AS rank_in_state
    FROM v_reading
    WHERE pollutant = 'PM10'
      AND observed_at = (SELECT MAX(observed_at) FROM fact_reading)
      AND avg_value IS NOT NULL
)
SELECT state, station_name, avg_value
FROM ranked
WHERE rank_in_state = 1
ORDER BY avg_value DESC;

-- 3. Coimbatore: every pollutant over time, with the change since the previous reading
SELECT station_name, pollutant, observed_at_ist, avg_value,
       avg_value - LAG(avg_value) OVER (
           PARTITION BY station_id, pollutant ORDER BY observed_at
       ) AS change_since_previous
FROM v_reading
WHERE city ILIKE '%Coimbatore%'
ORDER BY pollutant, observed_at;

-- 4. Which states report NA most often (latest hour)
SELECT state,
       COUNT(*) AS readings,
       COUNT(*) FILTER (WHERE NOT has_value) AS missing,
       ROUND(100.0 * COUNT(*) FILTER (WHERE NOT has_value) / COUNT(*), 1) AS pct_missing
FROM v_reading
WHERE observed_at = (SELECT MAX(observed_at) FROM fact_reading)
GROUP BY state
HAVING COUNT(*) >= 20
ORDER BY pct_missing DESC
LIMIT 10;

-- 5. Mean vs median per pollutant (latest hour): a big gap means a few extreme stations
SELECT pollutant,
       COUNT(avg_value) AS stations_with_value,
       ROUND(AVG(avg_value), 1) AS mean_value,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY avg_value) AS median_value,
       MAX(avg_value) AS max_value
FROM v_reading
WHERE observed_at = (SELECT MAX(observed_at) FROM fact_reading)
GROUP BY pollutant
ORDER BY pollutant;

-- 6. Coverage and missing data for every hour loaded
SELECT observed_at AT TIME ZONE 'Asia/Kolkata' AS hour_ist, stations, readings,
       readings_missing, pct_missing
FROM v_hourly_quality
ORDER BY observed_at;

-- 7. Coimbatore's daily summary (from the materialized view; run refresh_views.py first)
SELECT station_name, pollutant, day_ist, hours_reported, hours_with_value,
       day_min, day_max, day_mean
FROM mv_station_daily
WHERE city ILIKE '%Coimbatore%'
ORDER BY day_ist, pollutant;
