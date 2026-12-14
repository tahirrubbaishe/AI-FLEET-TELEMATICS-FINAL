# DTC & Engine Fault Diagnostic Documentation — A-Telematics Fleet Management
**Date:** Friday, November 27, 2026  
**Module:** Phase 4 — Engine Hours & Live Diagnostic Trouble Codes (DTC / Check Engine Alerts)  
**Backend Path:** `C:\Users\Administrator\Downloads\RAG BASED CHATBOT\Fleet-AI-Chatbot-NEW`

---

## 1. What Is This? (Plain-English Overview)
**DTC & Engine Fault Diagnostics** is an automated early-warning and maintenance system connected directly to your vehicles' GPS trackers (OBD-II / J1939):
* **DTC (Diagnostic Trouble Code):** The fault code a vehicle's onboard computer sends when an engine or electrical problem happens (such as `checkEngine`, `P0300` misfire, `overheating`, `oilPressure`, `powerCut`, or `lowBattery`).
* **Engine Hours Tracking:** Measures how long an engine has been running—including traffic and idling—so heavy trucks and generators get serviced on time even when they haven't driven many kilometers.
* **Automatic Workshop Dispatch:** Instead of waiting for a driver to call in a breakdown, A-Telematics detects the fault, logs it, and automatically creates a **`Pending` Diagnostic Work Order** on your Workshop Kanban board.

---

## 2. How to Use It (Admin & Workshop Step-by-Step Guide)

### A. Monitoring & Resolving Live Engine Faults
1. **Open the Fault Monitor:** Log in to the Admin Portal (`http://202.141.246`) -> click **Planner & Rules** -> open the **DTC & Engine Faults** tab.
2. **Automatic or Instant Scan:**
   - The server scans Traccar automatically every **15 minutes** in the background.
   - To check immediately, click **Scan Live DTC Events Now** at the top right.
3. **Review Alerts & Auto Work Orders:**
   - Each detected fault shows the **Vehicle**, **Fault / DTC Code**, **Severity** (`Critical` or `High`), **Details**, and the linked **`WO-<id>`** Work Order badge.
   - Duplicate protection ensures the system never creates spam duplicate Work Orders if a tracker sends the same fault multiple times while an open diagnostic job already exists.
4. **Repair & Approve in Workshop:**
   - Open **Workshop**, locate the **`DTC Diagnostic`** Work Order in **Pending**, and assign a **Workshop** and **Driver**.
   - Once the repair is completed and you click **Approve**, the system automatically records the vehicle's current odometer **and** current **Engine Hours** to reset its preventive maintenance baseline.
5. **Mark Alert Resolved:**
   - Return to **Planner & Rules -> DTC & Engine Faults** and click **Resolve** next to the repaired fault.

### B. Using Engine Hours in Preventive Maintenance Rules
1. Go to **Planner & Rules -> Rule Builder** and set **`trigger_hours`** (for example, `250` engine hours) alongside `trigger_km` and `trigger_days`.
2. The planner checks **whichever threshold hits first** (KM, Days, or Engine Hours) and automatically creates a `Pending` Work Order when due.

---

## 3. Technical Flow & Architecture
1. **Tracker -> Traccar (`public.tc_events` & `public.tc_positions`):**
   - Trackers write alarm/fault rows into `public.tc_events` (`type IN ('alarm', 'fault')`) and report cumulative engine runtime in `tc_positions.attributes.hours` (milliseconds -> hours via `/ 3,600,000`).
2. **Background & On-Demand Sync (`sync_traccar_fault_alerts`):**
   - Runs every **15 minutes** inside `run_planner_automation_loop` (`app/main.py`) and on demand via `POST /api/maintenance/planner/fault-alerts/sync`.
   - Tracks its scan cursor in `planner_sync_state` (`key = 'last_tc_event_id'`), initialized to `MAX(id)` of `public.tc_events` on first startup so old historical events do not flood the workshop.
3. **Severity Classification:**
   - **Critical:** `checkEngine`, `overheating`, `oilPressure`, `powerCut`, and OBD-II powertrain codes starting with `P0...`.
   - **High:** `fault`, `dtc`, `lowBattery`, `temperature`, `tampering`, `sos`, and codes starting with `P1/P2/P3/B0/C0/U0`.

---

## 4. Database Schema (`business` schema)

### A. `vehicle_fault_alerts`

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | `SERIAL PRIMARY KEY` | Internal alert ID |
| `tc_event_id` | `INTEGER UNIQUE` | Source `public.tc_events.id` (prevents duplicate alert ingestion) |
| `device_id` | `INTEGER NOT NULL` | Traccar `deviceid` |
| `vehicle_name` | `VARCHAR` | Vehicle display name from Traccar |
| `event_type` | `VARCHAR` | Traccar event type (`alarm` or `fault`) |
| `fault_code` | `VARCHAR` | Extracted alarm name or OBD-II DTC code (e.g., `checkEngine`, `P0300`) |
| `severity` | `VARCHAR` | `Critical` or `High` |
| `description` | `TEXT` | Human-readable fault summary and event timestamp |
| `status` | `VARCHAR` | `open` or `resolved` (default: `open`) |
| `work_order_id` | `INTEGER` | Linked Workshop `work_orders.id` |
| `event_time` | `TIMESTAMP` | Timestamp when the tracker reported the fault |
| `created_at` | `TIMESTAMP` | Timestamp when A-Telematics logged the alert |

### B. `planner_sync_state` & `maintenance_logs.engine_hours`
* `planner_sync_state (key, val)` stores `last_tc_event_id` so each scan only inspects new events.
* `maintenance_logs.engine_hours (DOUBLE PRECISION)` stores the vehicle's engine hours at the moment a completed Work Order is approved.

---

## 5. API Reference (`app/api/planner.py`)
All routes are mounted under `/api/maintenance` and protected by `Depends(require_portal_session)`:

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/maintenance/planner/fault-alerts?status=all` | Returns `{ items, summary: { total, open, critical } }` filtered by `all`, `open`, or `resolved`. |
| `POST` | `/api/maintenance/planner/fault-alerts/sync` | Manually triggers `sync_traccar_fault_alerts()` and returns `{ scanned_events, alerts_logged, diagnostic_wos_created }`. |
| `POST` | `/api/maintenance/planner/fault-alerts/{alert_id}/resolve` | Marks an open fault alert as `resolved`. |
