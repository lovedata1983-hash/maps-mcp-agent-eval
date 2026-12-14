-- Step 2 of 3: one row per segment, day type (weekday, saturday, sunday) and local hour for one week.
-- Weekday values are the average of the five weekdays; Saturday and Sunday are one day each.
-- Speeds come from Traffic Stats hourly_stats. Vehicles come from Traffic Volumes (modeled typical week,
-- joined on segment_id = dseg_id). Jam share = share of days with a harmonic mean speed under 60% of the limit.
-- Parameters: {stats}, {volumes} = your Traffic Volumes catalog.schema, {target}, {monday} = first day of the week.
CREATE OR REPLACE TABLE {target}.mmae_road_hours
COMMENT 'Hourly road context per segment, Los Angeles box, one week, for maps-mcp-agent-eval.'
AS
WITH h AS (
  SELECT s.dseg_id, s.speed_limit_kph,
         from_utc_timestamp(timestampadd(HOUR, h.hour_utc, timestamp(h.observation_date)), s.time_zone) AS lt,
         h.median_speed_kph, h.harmonic_speed_kph,
         element_at(h.speed_percentiles_kph, 3) AS p15, element_at(h.speed_percentiles_kph, 17) AS p85
  FROM {target}.mmae_road_segments s JOIN {stats}.hourly_stats h USING (dseg_id)
  WHERE h.observation_date BETWEEN DATE '{monday}' AND date_add(DATE '{monday}', 7) AND h.harmonic_speed_kph > 0
),
d AS (
  SELECT *, CASE dayofweek(lt) WHEN 1 THEN 'sunday' WHEN 7 THEN 'saturday' ELSE 'weekday' END AS day_type,
         hour(lt) AS hour_local
  FROM h WHERE to_date(lt) BETWEEN DATE '{monday}' AND date_add(DATE '{monday}', 6)
),
sp AS (
  SELECT dseg_id, day_type, hour_local, count(*) AS days,
         avg(median_speed_kph) AS median_kph, avg(p15) AS p15_kph, avg(p85) AS p85_kph,
         avg(int(harmonic_speed_kph < 0.6 * speed_limit_kph)) AS jam_share
  FROM d GROUP BY ALL
),
v AS (
  SELECT cast(segment_id AS BIGINT) AS dseg_id, aadt, aadt_by_day_hour AS a
  FROM {volumes}.aadt_segments
  WHERE region = 'losangeles' AND vintage_year = 2025 AND frc <= 4
    AND min_lon >= -118.67 AND max_lon <= -118.15 AND min_lat >= 33.70 AND max_lat <= 34.34
)
SELECT sp.*, v.aadt,
       CASE sp.day_type
         WHEN 'weekday' THEN (element_at(v.a, sp.hour_local + 1) + element_at(v.a, sp.hour_local + 25)
                              + element_at(v.a, sp.hour_local + 49) + element_at(v.a, sp.hour_local + 73)
                              + element_at(v.a, sp.hour_local + 97)) / 5
         WHEN 'saturday' THEN element_at(v.a, sp.hour_local + 121)
         ELSE element_at(v.a, sp.hour_local + 145) END AS vehicles_hour
FROM sp LEFT JOIN v USING (dseg_id)
