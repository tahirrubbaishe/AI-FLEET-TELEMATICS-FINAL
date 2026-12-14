# Fleet AI Enterprise Portal — Session Build & Engineering Documentation (Dec 1, 2026)

## 1. Executive Summary
Today we designed, built, verified, and deployed **four major production modules** on top of your existing FastAPI (`:3001`) + Caddy (`:8000`) + PostgreSQL (`public` Traccar `103,301+` vehicles & `business` enterprise schema) architecture, adhering strictly to **100% live database records (zero mock data)** and **modular file isolation**:
1. Live ETA & Polygon Geofence Studio (`ETA & Polygons`)
2. Global Auto-Detecting Fleet Compliance, Permits, Tolls & Citations (`Compliance & Tolls`)
3. Workshop Driver Assignment & Technician Management Module (`Workshop`)
4. Unified Real-Time Alert & Multi-Channel Dispatch Engine — Web + Driver Mobile API (`Alerts`)

---

## 2. Module-by-Module Technical Documentation

### Module 1: Live ETA & Polygon Geofence Studio (`ETA & Polygons`)
- **Backend:** `app/api/geofence_eta.py` (mounted in `app/main.py` at `/api/geofence-eta/*`)
- **Frontend:** `static/js/geofence_eta.js?v=10` (mounted in `static/index.html` `#view-geofence-eta`, dispatched via `static/script.js`, localized in `static/i18n/*.json` as `nav_geofence_eta`)
- **PostgreSQL Tables (`business` schema):**
  - `business.fleet_polygons`: Custom drawn & imported polygons (`name`, `zone_type` — `Hub`, `Customer Site`, `Restricted Zone`, `Toll / Border`, `color`, `coordinates_json`, `centroid_lat`, `centroid_lng`, `area_sq_km`, `max_dwell_mins`, `speed_limit_kmh`, `active`).
  - `business.polygon_eta_trips`: Live vehicle-to-polygon assignments (`device_id`, `vehicle_name`, `waypoint_polygon_id`, `dest_polygon_id`, `target_speed_kmh`, `status`, `last_inside`, `waypoint_cleared`, `dwell_alerted`, `entered_at`, `exited_at`).
  - `business.polygon_events`: Transition & alert audit log (`ENTERED_POLYGON`, `EXITED_POLYGON`, `WAYPOINT_CLEARED`, `BREACH_ALERT`, `OVER_DWELL_ALERT`).
- **Key Features Implemented:**
  - Interactive Leaflet click-to-draw polygon studio with undo/cancel, crisp white zoom controls (`#ge-map .leaflet-control-zoom`), initial-fit viewport lock (`_geDidInitialFit`) + manual `Fit Map` button, and one-click WKT `POLYGON` import from `public.tc_geofences`.
  - Multi-stop route corridors (`Stop 1 Checkpoint -> Final Destination`) with browser-side OSRM highway/street polyline routing (`router.project-osrm.org/route/v1/driving/...`) and road-adjusted ETA (`mins` + `PKT` arrival clock).
  - Automated 15-second point-in-polygon evaluation for Restricted Zone Breaches (`BREACH_ALERT`) and Over-Dwell Alerts (`OVER_DWELL_ALERT`).

### Module 2: Global Auto-Detecting Compliance, Permits, Tolls & Citations
- **Backend:** `app/api/rta.py` (`/api/rta/*`)
- **Frontend:** `static/js/rta.js?v=6`
- **PostgreSQL Enhancements:**
  - Added `country_code VARCHAR(12)` and `currency_code VARCHAR(10)` to `business.compliance_documents`, `business.mtag_transactions`, and `business.echallans`.
- **Key Features Implemented:**
  - Zero-Dropdown Smart Jurisdiction Classifier (`detect_jurisdiction()`): Eliminated manual region selection from the UI. When a user saves any Compliance Document, Electronic Toll, or Traffic Citation, the backend automatically detects the Country (`USA`, `UK`, `UAE`, `PAK`, `EU`, `KSA`, `IND`, or `GLOBAL`) and local Currency (`USD`, `GBP`, `AED`, `PKR`, `EUR`, `SAR`, `INR`) using regulatory/highway keyword rules first and falling back to the vehicle's live GPS bounding box in `public.tc_positions`.
  - Preserved `Send to Workshop` (`POST /api/rta/dispatch-workshop/{doc_id}`), status filters (`Valid`, `Expiring Soon (30d)`, `Expired`), CSV export, and live search across all `103,301+` vehicles.

### Module 3: Workshop Driver Assignment & Technician Management
- **Backend:** `app/api/maintenance.py` (`/api/maintenance/workshop/*`)
- **Frontend:** `static/js/workshop.js?v=101`
- **PostgreSQL Tables & Columns:**
  - `business.workshop_technicians`: `id`, `name`, `phone`, `specialty`, `workshop_id`, `hourly_rate`, `certification`, `status` (`Available`, `Busy`, `On Leave`), `notes`, `created_at`.
  - Added `technician_id INTEGER` and `technician_name VARCHAR(120)` to `work_orders`.
- **Key Features Implemented:**
  - Driver Assignment on Auto-Created Work Orders: Added `GET /workshop/drivers` and `POST /workshop/jobs/{job_id}/assign-driver`. Kept the main Workshop table `ACTION` column clean with `View Details` only, while making the `Unassigned` pill clickable and placing `Assign Driver / Change Driver` inside the `View Details` modal.
  - Complete Technicians Tab (`Technicians` sub-tab): Replaced placeholder with 4 live KPI cards (`Total Technicians`, `Available Now`, `Busy / On Job`, `Active Jobs Assigned`), search & status filters, `+ Add Technician` modal linked to real `workshops`, live active/completed job counts per mechanic, inline status switcher, and `Assign Technician` inside the job `View Details` modal.

### Module 4: Unified Real-Time Alert & Multi-Channel Dispatch Engine (Web + Mobile API)
- **Backend:** `app/api/alerts_engine.py` (mounted in `app/main.py` as `alerts_engine_router` at `/api/alerts/*` and `driver_alerts_router` at `/api/driver/notifications/*`)
- **Frontend:** `static/js/alerts_engine.js?v=3` embedded directly inside the existing Alerts page (`static/index.html` `#view-alerts`)
- **PostgreSQL Tables (`business` schema):**
  - `business.alert_rules`: Automated trigger-to-channel rules (`POLYGON_BREACH`, `POLYGON_DWELL`, `POLYGON_ENTRY_EXIT`, `COMPLIANCE_EXPIRY`, `WORKSHOP_JOB`, `ALL_EVENTS` -> `IN_APP`, `WHATSAPP`, `SMS`, `WEBHOOK`).
  - `business.alert_notifications`: Deduplicated cross-module notification inbox with delivery status and read/acknowledge tracking.
  - `business.alert_channels_config`: Gateway credentials storage for WhatsApp Cloud API, Twilio SMS, and Webhooks.
  - `business.driver_push_tokens`: Expo / FCM push token registry per driver (`driver_id`, `token`, `platform`, `device_id`).
- **Key Features Implemented:**
  - Preserved your existing Alerts page, Custom Alert modal, and Traccar event stream while adding the `WhatsApp / SMS Rules` drawer right inside `#view-alerts`.
  - Live Feed with one-click WhatsApp dispatch, Automation Rules builder, WhatsApp / SMS Gateways configuration + Send Live Test Alert, and Driver Mobile App Notification APIs (`POST /api/driver/notifications/push-token`, `GET /api/driver/notifications`, `PATCH /api/driver/notifications/{id}/read`).

---

## 3. Verified API Endpoints Summary

| Module | Base Prefix | Key Endpoints |
| :--- | :--- | :--- |
| **ETA & Polygons** | `/api/geofence-eta` | `GET /vehicles`, `GET/POST/DELETE /polygons`, `POST /import-traccar`, `GET/POST/DELETE /trips`, `GET /events` |
| **Global Compliance** | `/api/rta` | `GET /options`, `GET /summary`, `POST/DELETE /documents`, `POST /dispatch-workshop/{id}`, `POST /mtag`, `POST /echallans`, `PATCH /echallans/{id}/pay` |
| **Workshop & Techs** | `/api/maintenance/workshop` | `GET /drivers`, `POST /jobs/{id}/assign-driver`, `GET/POST /technicians`, `PATCH/DELETE /technicians/{id}`, `POST /jobs/{id}/assign-technician` |
| **Alerts & Mobile Push** | `/api/alerts` & `/api/driver/notifications` | `GET /feed`, `GET/POST/PATCH/DELETE /rules`, `POST /config`, `POST /test-dispatch`, `PATCH /read-all`, `POST /push-token`, `GET /driver/notifications` |