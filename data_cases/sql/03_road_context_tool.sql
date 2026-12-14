-- Step 3 of 3 (optional): a Unity Catalog SQL table function an agent can call as a tool, for running the data
-- cases. Databricks can expose Unity Catalog functions to agents through its managed MCP servers.
-- Give it a point, a day type and an hour; get back the nearest road, its posted limit, usual speeds and vehicles.
-- Parameters: {target}
CREATE OR REPLACE FUNCTION {target}.road_context(
  lon DOUBLE COMMENT 'Longitude in decimal degrees (WGS84), -118.67 to -118.15.',
  lat DOUBLE COMMENT 'Latitude in decimal degrees (WGS84), 33.70 to 34.34.',
  day_kind STRING COMMENT 'One of: weekday, saturday, sunday.',
  local_hour INT COMMENT 'Hour of the day in Pacific time, 0 to 23 (8 means 8:00-8:59 am).',
  heading_deg INT DEFAULT NULL COMMENT 'Optional travel heading in degrees (0 = north, 90 = east) to pick the direction of the road.'
)
RETURNS TABLE (
  street_name STRING, frc INT, bearing_deg INT, snap_distance_m DOUBLE, speed_limit_mph DOUBLE,
  median_mph DOUBLE, p15_mph DOUBLE, p85_mph DOUBLE, jammed_share_of_days DOUBLE, days INT,
  vehicles_in_hour BIGINT, vehicles_per_day BIGINT
)
COMMENT 'Historical road context for a point and hour in the Los Angeles box: the nearest road segment (street name, road class FRC, posted speed limit), its median speed and 15th-85th percentile speed in that hour, the share of days it was jammed and the modeled vehicles in that hour and per day in that direction. Speeds are from one week; weekday is the average of the five weekdays. Returns no row when no road of FRC 0-4 is near. Not live traffic.'
RETURN
SELECT n.street_name, n.frc, n.bearing_deg, round(n.dist_m, 1),
       round(n.speed_limit_kph / 1.609344), round(r.median_kph / 1.609344, 1), round(r.p15_kph / 1.609344, 1),
       round(r.p85_kph / 1.609344, 1), round(r.jam_share, 2), r.days, round(r.vehicles_hour), r.aadt
FROM (
  SELECT s.*, st_distancesphere(st_point(lon, lat), st_closestpoint(st_geomfromwkt(s.geometry_wkt), st_point(lon, lat))) AS dist_m
  FROM {target}.mmae_road_segments s
  WHERE array_contains(h3_kring(h3_longlatash3string(lon, lat, 9), 1), s.h3_r9)
  ORDER BY st_distancesphere(st_point(lon, lat), st_closestpoint(st_geomfromwkt(s.geometry_wkt), st_point(lon, lat)))
           + coalesce(abs(((s.bearing_deg - heading_deg + 540) % 360) - 180) / 10, 0)
  LIMIT 1
) n
LEFT JOIN {target}.mmae_road_hours r
  ON r.dseg_id = n.dseg_id AND r.day_type = lower(day_kind) AND r.hour_local = local_hour
