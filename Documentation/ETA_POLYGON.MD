
Live ETA & Polygon Geofence Studio — Complete Module Documentation


1. Overview & Purpose

The Live ETA & Polygon Geofence Studio (ETA & Polygons) enables fleet dispatchers to draw custom geographic boundaries (polygons) on an interactive map, assign live GPS-tracked vehicles (103,301+ devices from Traccar) to single-destination or multi-stop corridors, calculate real-time road-adjusted ETAs, and automatically log entry, exit, waypoint clearance, restricted-zone breaches, and over-dwell alerts.

Core Capabilities

• Interactive Polygon Drawing: Click-to-draw custom zones (Hub, Customer Site, Restricted Zone, Toll / Border) with automatic centroid and surface area (km²) calculation.
• Traccar Geofence Import: One-click import of existing WKT POLYGON geofences from public.tc_geofences.
• Real-Time Road Routing & ETA Engine: Combines live GPS coordinates and speed (public.tc_devices + public.tc_positions) with browser-side OSRM highway/street routing (router.project-osrm.org) and fallback target speed to compute remaining distance (km), ETA (minutes), and exact arrival clock time (PKT).
• Multi-Stop Route Corridors: Supports an optional Stop 1 Checkpoint Polygon prior to the Final Destination Polygon, automatically advancing from Leg 1 to Leg 2 when the vehicle enters the checkpoint zone.
• Automated Event & Alert Detection: Evaluates point-in-polygon geometry every 15 seconds to log ENTERED_POLYGON, EXITED_POLYGON, WAYPOINT_CLEARED, BREACH_ALERT (entry into a Restricted Zone), and OVER_DWELL_ALERT (staying inside a zone longer than max_dwell_mins).

2. File & Architecture Map


Layer	File Path	Responsibility
Backend Router	app/api/geofence_eta.py	FastAPI router (/api/geofence-eta/*), PostgreSQL table auto-migration, ray-casting point-in-polygon math, Haversine distance, ETA calculation, and event/alert logging.
App Registration	app/main.py	Mounts geofence_eta_router into the FastAPI application.
Frontend View	static/js/geofence_eta.js (v10)	Leaflet map studio, click-to-draw polygon tools, OSRM road route renderer, KPI strip, live ETA table, saved zones list, and event feed.
HTML & Nav Mount	static/index.html	Sidebar navigation item (data-view="geofence-eta"), view container (#view-geofence-eta / #geofence-eta-root), light zoom control CSS (#ge-map .leaflet-control-zoom), and script include.
View Dispatcher	static/script.js	Calls window.initGeofenceEta() when switching to the geofence-eta view.
Localization	static/i18n/*.json	Defines "nav_geofence_eta": "ETA & Polygons" across all 10 locale files.


3. Database Schema (business Schema)

Tables are created and migrated automatically on first request via ensure_tables(db):

business.fleet_polygons

Stores active custom and imported polygon zones.
• id (SERIAL PRIMARY KEY) — Unique polygon ID.
• name (VARCHAR(120)) — Zone display name (e.g., PORT QASIM, GULSHAN).
• zone_type (VARCHAR(40)) — Hub, Customer Site, Restricted Zone, Toll / Border, or Traccar Import.
• color (VARCHAR(20)) — Hex fill/stroke color on the map.
• coordinates_json (TEXT) — JSON array of [lat, lng] vertices.
• centroid_lat, centroid_lng (DOUBLE PRECISION) — Geometric center used for routing and distance calculations.
• area_sq_km (DOUBLE PRECISION) — Calculated planar surface area in square kilometers.
• max_dwell_mins (INT, default 60) — Dwell threshold before triggering OVER_DWELL_ALERT.
• speed_limit_kmh (INT, default 80) — Zone speed threshold.
• active (BOOLEAN, default TRUE) — Soft-delete flag.

business.polygon_eta_trips

Stores live vehicle-to-polygon tracking assignments.
• id (SERIAL PRIMARY KEY) — Trip assignment ID.
• device_id (INT) — Foreign reference to public.tc_devices.id.
• vehicle_name (VARCHAR(120)) — Cached device/plate name.
• waypoint_polygon_id (INT, nullable) — Optional Stop 1 checkpoint polygon ID.
• dest_polygon_id (INT) — Final destination polygon ID.
• target_speed_kmh (DOUBLE PRECISION, default 55) — Fallback speed used when vehicle speed < 12 km/h.
• planned_arrival (TIMESTAMP, nullable) — Optional SLA target timestamp.
• status (VARCHAR(30)) — Active or Arrived.
• last_inside (BOOLEAN) — Previous evaluation state used to detect entry/exit transitions.
• waypoint_cleared (BOOLEAN) — TRUE once the vehicle enters waypoint_polygon_id.
• dwell_alerted (BOOLEAN) — Prevents duplicate OVER_DWELL_ALERT entries during a single visit.
• entered_at, exited_at (TIMESTAMP) — Timestamps of last zone entry and exit.

business.polygon_events

Immutable audit log of all geofence transitions and alerts.
• id (SERIAL PRIMARY KEY), device_id, vehicle_name, polygon_id, polygon_name, event_type (ENTERED_POLYGON, EXITED_POLYGON, WAYPOINT_CLEARED, BREACH_ALERT, OVER_DWELL_ALERT), lat, lng, speed_kmh, event_time.

4. REST API Reference (/api/geofence-eta)

All endpoints require a valid portal session (Depends(require_portal_session)).

Method	Endpoint	Description
GET	/api/geofence-eta/vehicles?q=	Searches active vehicles in public.tc_devices joined with live public.tc_positions (speed * 1.852 converted from knots to km/h).
GET	/api/geofence-eta/polygons	Lists all active polygons with parsed coordinates arrays.
POST	/api/geofence-eta/polygons	Creates a polygon (min 3 vertices), calculates centroid & area_sq_km, and returns {id, centroid_lat, centroid_lng, area_sq_km}.
DELETE	/api/geofence-eta/polygons/{poly_id}	Soft-deletes a polygon (active = FALSE).
POST	/api/geofence-eta/import-traccar	Imports non-duplicate WKT POLYGON geofences from public.tc_geofences.
GET	/api/geofence-eta/trips	Evaluates all active trips against live GPS telemetry, updates entry/exit/dwell/breach states, and returns {kpis, trips}.
POST	/api/geofence-eta/trips	Assigns a vehicle (device_id) to a dest_polygon_id with optional waypoint_polygon_id and target_speed_kmh.
DELETE	/api/geofence-eta/trips/{trip_id}	Removes a tracked trip assignment.
GET	/api/geofence-eta/events	Returns the latest 100 polygon transition and alert events.


5. Spatial & ETA Algorithms

1. Point-in-Polygon Detection (point_in_poly): Uses the even-odd ray-casting algorithm across polygon vertices [lat, lng] to determine whether a vehicle's live GPS coordinate is inside the boundary.
2. Multi-Leg Distance & ETA Calculation:
	• If an uncleared waypoint_polygon_id exists: Distance = Haversine(Vehicle, Checkpoint) + Haversine(Checkpoint, Destination).
	• Otherwise: Distance = Haversine(Vehicle, Destination).
	• Effective Speed: Uses live GPS speed if = 12 km/h; otherwise uses target_speed_kmh (default 55 km/h) so parked or idling vehicles still show realistic ETAs.
	• Road-Adjusted ETA: \(\text{ETA (mins)} = \max\left(1, \text{round}\left(\frac{\text{Distance} \times 1.22}{\max(\text{Effective Speed}, 15)} \times 60\right)\right)\), formatted as both remaining minutes and HH:MM arrival time in Asia/Karachi (UTC+5).
3. Map Road Geometry Rendering (_geDrawRoadRoute): Queries OSRM (https://project-osrm.org{lng},{lat};...) directly from the browser and caches returned highway polylines in _geRouteCache. Map viewport auto-fit runs only on initial load (_geDidInitialFit) so manual zoom/pan is preserved across 15-second live refreshes.

6. Dispatcher User Guide

1. Create a Polygon Zone:
	• Open ETA & Polygons in the left sidebar and click + Draw Polygon.
	• Click 3 or more points on the map around your depot, customer site, or restricted area (Undo Point removes the last vertex).
	• In 1. Save Drawn Polygon Zone, enter a Zone Name, select Zone Type, Color, and Max Dwell (mins), then click Save Polygon.
2. Assign a Vehicle for Live ETA Tracking:
	• In 2. Assign Vehicle Live ETA to Polygon, search by plate or device ID and select a vehicle.
	• Optionally choose a Stop 1 Checkpoint, choose the Final Polygon, set the Fallback Speed km/h, and click Start Live ETA Tracking.
3. Monitor Live Progress & Alerts:
	• Map Markers: Orange circle = En Route; Green circle = Inside Destination Polygon; Solid colored road line = Driving route corridor. Use Fit Map anytime to re-center all zones and vehicles.
	• Risk & Alert Badges: On-Time, Arrived, Breach! (vehicle entered a Restricted Zone), or Dwell Exceeded (vehicle remained inside longer than max_dwell_mins).