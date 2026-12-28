# Offline deletion (SEC-04)

Škoda Analytics has no deletion function in its user interface. Data is
deleted offline with standard SQLite tools, directly on the data set in the
Home Assistant configuration directory. Each path below removes its data
consistently: afterwards `PRAGMA integrity_check` and
`PRAGMA foreign_key_check` pass.

Deleted content may still be contained in existing Home Assistant backups;
their retention is up to you. The deletion is not forensic: freed pages are
overwritten only by later writes, unless you run `VACUUM` as shown below.

## Before you start

1. Stop Home Assistant. Never open `observations.db` while Home Assistant
   runs.
2. Make a copy of `skoda_analytics/observations.db` in the configuration
   directory and keep it until you have checked the result.
3. Open the data set with the SQLite command line tool:

   ```sh
   sqlite3 /config/skoda_analytics/observations.db
   ```

4. Run `PRAGMA foreign_keys = ON;` first in every session.

## Delete the data of one vehicle

Find the vehicle by its label:

```sql
SELECT vehicle_id, label FROM vehicle;
```

Replace `VEHICLE_ID` with the value of the vehicle and run:

```sql
-- delete: vehicle
BEGIN IMMEDIATE;
-- The evaluation (trips and charging) is derived from the data deleted here:
-- empty it, invalidate it and raise the restore generation (D-35).
DELETE FROM segment_link;
DELETE FROM finding;
DELETE FROM charging_segment;
DELETE FROM wallbox_session;
DELETE FROM segment;
DELETE FROM eval_run;
UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)
  WHERE key IN ('generation', 'eval_invalid_count');
UPDATE meta SET value = 'all' WHERE key = 'eval_invalid_from';
DELETE FROM imported_state WHERE binding_id IN
  (SELECT binding_id FROM binding WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM gap WHERE binding_id IN
  (SELECT binding_id FROM binding WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM observation WHERE binding_id IN
  (SELECT binding_id FROM binding WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM trip_conflict WHERE trip_id IN
  (SELECT trip_id FROM imported_trip WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM imported_trip WHERE vehicle_id = 'VEHICLE_ID';
DELETE FROM import_run WHERE vehicle_id = 'VEHICLE_ID';
-- The entries of the logbook for this vehicle.
DELETE FROM correction_target WHERE command_no IN
  (SELECT command_no FROM correction WHERE vehicle_id = 'VEHICLE_ID');
DELETE FROM correction WHERE vehicle_id = 'VEHICLE_ID';
DELETE FROM binding WHERE vehicle_id = 'VEHICLE_ID';
DELETE FROM vehicle WHERE vehicle_id = 'VEHICLE_ID';
COMMIT;
```

The first statements empty the six evaluation tables (segments, charging
segments, wallbox sessions, findings, links and runs), in the order the
foreign keys allow, and raise the restore generation. They are replaceable:
the next start rebuilds all of them from the remaining data. The `meta` key
`eval_published_run` stays, so run numbers keep rising.

The drivers stay, because they belong to all vehicles. Their names are
removed as described below.

Remove the vehicle in Home Assistant as well (hub → vehicle → delete), or it
is recorded again under a new identity on the next start.

## Delete the location data

Removes the coordinates of the parking position from all stored
observations and the start and end coordinates of all imported trips. The
parking position state itself (activity context) is kept; the imported Home
Assistant history never contains coordinates.

```sql
-- delete: location
BEGIN IMMEDIATE;
-- The evaluation (trips and charging) is derived from the data deleted here:
-- empty it, invalidate it and raise the restore generation (D-35).
DELETE FROM segment_link;
DELETE FROM finding;
DELETE FROM charging_segment;
DELETE FROM wallbox_session;
DELETE FROM segment;
DELETE FROM eval_run;
UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)
  WHERE key IN ('generation', 'eval_invalid_count');
UPDATE meta SET value = 'all' WHERE key = 'eval_invalid_from';
UPDATE observation
  SET attrs = json_remove(attrs, '$.latitude', '$.longitude', '$.gps_accuracy')
  WHERE attrs IS NOT NULL
    AND binding_id IN (SELECT binding_id FROM binding
                       WHERE role = 'device_tracker.parking_position');
UPDATE imported_trip
  SET start_lat = NULL, start_lon = NULL, end_lat = NULL, end_lon = NULL,
      raw = json_remove(raw, '$.start', '$.end');
UPDATE trip_conflict SET raw = json_remove(raw, '$.start', '$.end');
COMMIT;
```

Notes in the logbook are free text and are not searched for places: delete
them as described below if they name any.

The evaluation tables contain no coordinates. They are emptied and rebuilt
here as well, so that no path leaves a derived result behind that does not
match the stored data.

Revoke the location consent of the vehicle as well (vehicle → Reconfigure →
"Name, battery, recording"), or new coordinates are recorded after the
next start. Revoking it also revokes "Also coordinates of imported
trips", so later trip imports keep no coordinates.

## Delete the name of a driver

Find the driver:

```sql
SELECT driver_id, name, active FROM driver;
```

Replace `DRIVER_ID` and run. The trips stay assigned to the driver, who is now
called `Deleted` and a part of the random ID:

```sql
-- delete: driver
BEGIN IMMEDIATE;
UPDATE driver SET name = 'Deleted ' || substr(driver_id, 1, 8), active = 0
  WHERE driver_id = 'DRIVER_ID';
UPDATE correction SET digest = '' WHERE driver_id = 'DRIVER_ID';
COMMIT;
```

The log of the commands never contains a name. The emptied digests belonged to
commands that had carried it.

## Delete all notes

```sql
-- delete: notes
BEGIN IMMEDIATE;
UPDATE correction SET digest = '', fields = json_remove(fields, '$.note')
  WHERE json_extract(fields, '$.note') IS NOT NULL;
COMMIT;
```

## Delete the whole data set

Remove the hub integration in Home Assistant first, then delete the file and
its journal:

```sh
rm /config/skoda_analytics/observations.db /config/skoda_analytics/observations.db-journal
```

The file contains the evaluation tables, so nothing derived remains. A new
file starts with generation 1 and a full rebuild.

Renamed data sets of a fresh start (`observations.<time>.retired.db`) are
separate files; delete them the same way.

## Check the result

```sql
-- check
PRAGMA integrity_check;
PRAGMA foreign_key_check;
```

`integrity_check` must return `ok`, and `foreign_key_check` must return no
rows. Optionally run `VACUUM;` to rebuild the file without the freed pages.
Then start Home Assistant again.
