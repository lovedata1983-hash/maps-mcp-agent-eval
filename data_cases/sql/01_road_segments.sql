-- Step 1 of 3: a small copy of the Traffic Stats road segments for the Los Angeles box (road classes FRC 0-4).
-- Parameters: {stats} = your Traffic Stats catalog.schema, {target} = a catalog.schema you can write to.
CREATE OR REPLACE TABLE {target}.mmae_road_segments
COMMENT 'Traffic Stats road segments (FRC 0-4) in the Los Angeles box, for maps-mcp-agent-eval.'
AS SELECT dseg_id, street_name, frc, speed_limit_kph, bearing_deg, length_m, h3_r9, geometry_wkt, time_zone
FROM {stats}.segments
WHERE region = 'losangeles' AND frc <= 4 AND speed_limit_kph > 0
  AND min_lon >= -118.67 AND max_lon <= -118.15 AND min_lat >= 33.70 AND max_lat <= 34.34
