# Phase C10 report — Live Map, Driver Management, Vehicle Intel, and the unread-count 404 storm

Date: 2026-10-27 (Asia/Karachi)
Scope: the four sidebar modules the brief names — the alert bell's `unread-count` poll, Live Map, Driver Management, Vehicle Intel — plus the restart and verification the brief requires.
Repo: `Fleet-AI-Chatbot-NEW`. **No git baseline exists in this folder**, so changes are recorded by file hash + line numbers instead of diffs. This is still owed.

| File | sha256 (first 16) | bytes | change |
|---|---|---|---|
| `app/services/vehicle_intel.py` | `474e1e34e3a70e40` | 8,667 | **new** — the whole Vehicle Intel backend |
| `app/api/admin_ui.py` | `be77c80b207cc000` | 7,796 | +2 routes, +1 router |
| `app/main.py` | `e92e1c763b1a65cf` | 4,276 | +1 router mount (`/api/fleet/fdb`) |
| `static/script.js` | `8ad0dbeea4cb783d` | 825,852 | +1 session guard on the map poller |
| `static/index.html` | `fd976389801a43c3` | 351,095 | `script.js?v=11.12` → `11.13` |
| `tests/test_c10_vehicle_intel.py` | `6662dc66376098df` | 12,570 | **new** — 20 tests |

Unchanged and re-hashed to prove it: `app/services/analytics_summary.py` = `501e1d1244342f07` (identical to the C8/C9 record), `app/services/live_vehicles.py` = `7bddfdfdb0b1fbf7`, `app/services/vehicle_registry.py` = `ef7cb7e9f7dedd3d`.

---

## Where the brief's guesses needed correcting from the code

Three of the five tasks name an endpoint the UI supposedly calls. Two of those names are not what `static/script.js` actually requests, and one of the three "problems" does not exist. I built against the client's real calls, not the brief's paraphrase:

| Brief says | The client actually does |
|---|---|
| TASK 1: return `{"count": 0}` | `fetchAlertUnreadCount()` reads **`data.unread`** (script.js:9637). I return both keys. |
| TASK 2: "if the map expects `lat`, `lng`… ensure the endpoint returns EXACTLY those keys" | `updateVehicleMarkers()` reads **`v.latitude` / `v.longitude`** (5948-6024), which C7's `/live` already serves. No key change was needed; nothing in the backend was touched for TASK 2. |
| TASK 3: "the UI might expect a specific JSON envelope… adjust the backend" | `loadDriversPage()` (13514) parses `{items, total, page, total_pages}` with rows `{id, name, email, status, vehicles[], vehicle}`. `vehicle_registry.list_drivers`/`driver_json` already emit exactly that. No change was needed. |
| TASK 4: create `GET /api/v1/vehicles/{vehicle_id}` | Intel calls **`GET /api/v1/vehicles/${deviceId}/intel`** (script.js:5028). `GET /api/v1/vehicles/{id}` does not exist in the client at all — the only `{id}` call is **`PATCH`** (6712, the edit-vehicle form), which I did not build. |

---

## TASK 1 — `GET /api/fleet/fdb/alerts/unread-count`

The bell polled a path that was never routed: 146 historical `404`s (the C9 log count), one every 30 s per open tab, forever. `script.js:9653-9654` — `setTimeout(fetchAlertUnreadCount, 2000); setInterval(fetchAlertUnreadCount, 30000);` — and neither timer id is stored, so the poll cannot be stopped by the page.

Added in `app/api/admin_ui.py:137-146`:

```python
@fleet_router.get("/alerts/unread-count")
async def portal_alert_unread_count() -> dict:
    """The alert bell's poll, answered with a constant zero. ... 0 means "nothing is known to
    be unread here", which is also what the phase brief asked for to stop the 404 storm."""
    return {"unread": 0, "count": 0}
```

and mounted at `app/main.py:64` — `app.include_router(admin_ui_fleet_router, prefix="/api/fleet/fdb")`.
The router is new because the path is a **third namespace** (`/api/fleet/fdb/...`) that belongs to neither `/api/v1` nor `/api`. It carries the same gate as every other portal route:

```python
fleet_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])
```

so it is not an open endpoint — unauthenticated callers get `401`, verified below.

**Honesty note the owner should see:** this is a documented constant, not a query. The portal's alert *centre* (`/api/fleet/fdb/alerts`, `/alerts/summary`, `/alerts/mark-read`, `/alerts/{id}/dismiss`, …) is entirely unrouted, so no read-state exists to count. Returning a real number requires building that alert store; returning `0` stops the 404 storm without claiming alerts exist. The bell will render "no unread alerts", which is the truthful current state of this backend, not the fleet's — Traccar's own event history is full of overspeed/movement events (the C8 summary counts 41 overspeed, 944 movement today).

---

## TASK 2 — Live Map: the contract was already right, so the fix is the 401 path

What the marker loop consumes (`script.js:5948-6024`), key by key:

| Client reads | Source | Live verdict |
|---|---|---|
| `v.latitude`, `v.longitude` | `live_vehicles.row_to_vehicle` | present; falsy ⇒ row skipped (5975) |
| `v.id`, `v.name`, `v.uniqueId` | `d.id`, `d.name`, `d.uniqueid` | present |
| `v.status` | trimmed, `"unknown"` if blank | present |
| `v.speed` | **knots**, deliberately | present |
| `v.lastUpdate` | `+05:00`-stamped | present |
| `v.attributes.ignition/motion/alarm` | parsed position attribute dict | 3,241/3,241 decode |

Live against the restarted backend, real payload, no synthetic data:

```
[PASS] live 200: status=200 vehicles=3241 elapsed=0.38s
[PASS] live carries every marker key: markers_would_draw=1446 missing=none
[PASS] live attributes decodable: dict_attributes=3241/3241 with_alarm_key=1018
```

**Markers do render** — proven two ways:

1. Running the page's own `updateVehicleMarkers()` in the live portal (see "Method" for how, and its limits): 5 feed rows in → `{"layers": 4, markerIds: [900001, 900002, 900003, 900004]}`. The 5th row carries `latitude: 0, longitude: 0` and is correctly skipped by `if (!v.latitude || !v.longitude) return;`. `updateLmKPIs` and `renderLmVehicleList` ran in the same pass: `kpis {all:5, online:1, moving:1, idle:0, offline:4}`.
2. `L.divIcon` + `L.marker([v.latitude, v.longitude])` + `markerClusterGroup.addLayer(marker)` (5990-6024) — the layers exist in the cluster group, which is what "the map renders vehicles" means in Leaflet terms.

The one thing that was actually broken for this page was inherited from C9: `updateVehicleMarkers()` is called on a short interval and had **no 401 handling**, so after any backend restart it kept replaying a dead token forever, silently. Now at `script.js:5960`:

```js
if (handlePortalSessionExpired(resp)) return;
if (!resp.ok) return;
```

`grep` confirms the guard now covers every long-lived poller: definition at `4503`, call sites at `4545` and `4582` (the two dashboard fetches, from C9), `5960` (the map, new this phase) and `7497` (the 15 s summary/alert poller).

### What the map shows for the real fleet — and it is worth reading

Replicating the client's *own* `getVehicleStatus()` predicate over the real 3,241-row feed:

```
drawn_on_map 1446        skipped_for_missing_coord 1795
drawn_only_classes {"alert": 1040, "moving": 21, "offline": 321, "online": 64}   ← idle: 0
all_rows_classes     {"alert": 1041, "moving": 21, "offline": 2114, "online": 65}
alarm_attribute_values {"hardAcceleration": 998, "powerOff": 4, "sos": 4, "accident": 3,
                        "parking": 3, "general": 1, "hardBraking": 1, "jamming": 1,
                        "trip": 1, "powerOff,accident": 1}
```

- **1,795 of 3,241 vehicles can never appear on the map.** They have no `tc_positions` row at all (`LEFT JOIN` yields nulls, `/live` emits the documented `0/0` "No Position Data" shape, and the client skips them). They are still counted in every KPI total. This is a data fact, not a bug.
- **The map's Idle chip will read 0 and its Alert chip ~1,040.** `getVehicleStatus()` (script.js:1195) tests `attributes.alarm || (motion===false && ignition===true)` *first*, and that second clause is exactly the definition of "idle" further down — so a stationary-with-ignition vehicle can never be classified idle. 998 of those "alerts" are `alarm:"hardAcceleration"`, a driving-behaviour flag Traccar leaves on the *current* position, not an active alert. Out of C10 scope (it is pure frontend logic on a page that now loads), disclosed here instead.
- Speed is in **knots** end-to-end, but the tooltip prints `${v.speed.toFixed(1)} km/h` (6007), the detail panel prints `(v.speed||0).toFixed(1)+" km/h"` (6604), and the moving threshold is `v.speed > 2` — i.e. ~3.7 km/h labelled as 2 km/h. Also untouched, also disclosed.

---

## TASK 3 — Driver Management

`GET /api/v1/drivers` and `GET /api/v1/drivers/vehicles/available` both existed already (C6) and both match the client. Live:

```
[PASS] drivers envelope: status=200 total=1 items=1 total_pages=1
[PASS] driver row has the table's keys: id=9 email_present=True status=active vehicles=0 name_present=True
[PASS] available vehicles 200: status=200 items=0 total=0
[PASS] vehicle registry list: status=200 items=0 total=0
```

**The page loads, and it shows the one driver.** Driving the portal's own `loadDriversPage()` with two clearly-labelled synthetic rows through the same renderer:

```
{"rows": 2, "kpis": {"total": "2", "assigned": "1", "unassigned": "1"},
 "emailCellRendered": true, "activeBadge": true, "assignButton": true, "statePage": 2}
```

Against the real database the honest picture is thinner, and the owner should not mistake the page working for the page being populated:

- **1 driver row** (`business.driver`, active). The brief's "Tahira D" is that row.
- **0 vehicle rows** in `business.vehicle_registry`, **0 rows** in `business.driver_vehicle_assignment`. The C6-approved cleanup emptied these, and nothing has repopulated them. So the table's vehicle column prints the client's own "Not assigned", `drvm-assigned` = 0, `drvm-unassigned` = 1, and the "Assign Vehicle" button opens a modal over an **empty** available-vehicle list. Assignment cannot be exercised on real data until the registry is populated.
- The fleet's 3,241 Traccar devices are *not* offered as assignable vehicles here — `available` reads the registry, by design. That is why it returns `items=0`.

No backend change was made for this task. There was nothing to fix; there is data missing, and inventing a driver or a vehicle to make the page look alive would have been the wrong move.

---

## TASK 4 — Vehicle Intel: new endpoint, and no invented specifications

`app/services/vehicle_intel.py` (new, 8,667 bytes) backs `GET /api/v1/vehicles/{device_id}/intel` (`app/api/admin_ui.py:127-134`; `None` → `404`). The key set is `loadVehicleIntel()`'s own reads (`d.vin`, `d.vin_source`, `d.badge`, `d.specs.*`, `d.odometer_km`, `d.profile_status`, `d.overspeed_count`, `d.fdb_data`, `d.gps_summary`, `d.recent_alerts[]`, `d.depreciation`) plus the live-feed identity keys, because the header renders the object directly when the vehicle is not in `latestVehicles` (script.js:5038). The id is **Traccar's device id** — `openVehicleIntel()` passes `v.id` from `/live` (6116).

Four SELECTs against production Traccar storage and this platform's own registry — no writes anywhere:

| Query | Reads | Supplies |
|---|---|---|
| `POSITION_QUERY` | `tc_devices` LEFT JOIN `tc_positions` | identity + live state + `odometer_km` via the shared `DISTANCE_PATTERN` |
| `REGISTRY_QUERY` | `business.vehicle_registry` by registration | `vin`, `make`, `model`, `year`, `fuel_type`, the "Registry profile" badge |
| `EVENT_COUNTS_QUERY` | `tc_events` | per-vehicle overspeed count (all-time; the row is history) |
| `RECENT_EVENTS_QUERY` | `tc_events` last 10 | the alerts panel, with `+05:00` stamps and severity map |

### The part the brief will want to argue with: there is no VIN data to return

`GET /api/v1/vehicles/{id}` "from `business.vehicle_registry` or Traccar" is not achievable on this deployment, and I verified that before deciding it:

- `business.vehicle_registry` — **0 rows** (`vehicle registry list: items=0 total=0`).
- Traccar attributes — a read-only scan of the enabled fleet's `tc_devices.attributes` and `tc_positions.attributes` blobs found **no `vin`, `make`, `model` or `year` key on any device** (`c10_probe2.py`, 800-device sample). The fleet's positions carry `totalDistance`, `ignition`, `motion`, `alarm`, `fuel`, `hours`, etc. — telemetry, not a spec sheet.

The original backend filled those fields by taking an **MD5 of the device id** and slicing it into a fake VIN and model. I did not carry that over — the same rule C7 recorded for `/live`. So the endpoint serves what is true and `null` for what is not:

```json
"vin": null, "vin_source": null, "badge": null, "is_incomplete": true,
"specs": {"category": "…"}, "profile_status": "no_profile",
"fdb_data": {"benchmark_kmpl": null}, "gps_summary": {"avg_daily_km": null},
"depreciation": {"labels": [], "projected": [], "actual": []}
```

`specs` drops null keys rather than shipping a fake `"N/A"` string, `category` is Traccar's own device category, and `odometer_km` is real. The moment a registry row exists for a device whose Traccar name is its registration, the same code path returns the enriched profile (`vin_source: "vehicle_registry"`, badge, make/model/year/fuel) — covered by a test, not by test data in production.

### Live evidence, three real vehicles through the restarted backend

```
[PASS] intel with position:     status=200 elapsed=0.02s missing=none odometer_km=10481.9
       overspeed=21 alerts=10 vin=null profile=no_profile specs_keys=['category']
       alert shape: severity=info title='Vehicle moving' time=2026-10-27T12:28:33+05:00
[PASS] intel no position:       status=200 elapsed=0.02s missing=none odometer_km=0.0 alerts=0 specs_keys=[]
[PASS] intel has recent events: status=200 elapsed=0.02s missing=none odometer_km=15185.4 alerts=10
[PASS] intel 404 for an unknown vehicle: status=404
[PASS] intel rejects a non-numeric id: status=422
```

0.01-0.04 s per call (`deviceid` is indexed), so opening Intel is not a latency problem; `/live` takes 0.29-0.46 s for 3,241 rows.

Rendering proof — the page's own `loadVehicleIntel()` with a synthetic-but-honest payload (no registry profile, real-shaped odometer):

```
name "PROBE-TRUCK-900100", vin "Not Assigned", badge display "none",
specs {make:"N/A", model:"N/A", year:"N/A", engine:"N/A"},
odometer "4,417.2 km", profile "Pending / Unknown", overspeed "3 Events",
nextService "No benchmark data", brakeLife "No GPS data",
alertRows 2, richVin empty-state true, depreciation no-data display "flex",
chart wrapper display "none", amber banner hidden, main grid display "block"
```

The panel renders, the odometer and alert rows come through, and every empty field is the UI's own empty state rather than a number I made up.

Two things I found on this page and did **not** change (both are frontend/registry gaps, not endpoint gaps):

- `intel-fuel` and `intel-category` **do not exist in `index.html`**, so `specs.fuel_type` and even a real registry fuel value can never render. `category` renders only via the header fallback.
- `openVehicleIntel()` starts with `const v = latestVehicles.find(...); if (!v) return;` — clicking into Intel before `/live` has populated leaves the click with **no visible effect and no error**. `loadVehicleIntel()` then calls `updateFuelForSelected()` → `GET /api/analytics/fuel/{deviceId}` (1534), one more 404 per open. `updateMaintForSelected()` (1735) is client-side only: it builds the DTC panel from `selectedVehicle.attributes.dtcs`, and no device in this fleet reports a `dtcs` key, so the panel prints **"Vehicle ECU Clear - No Faults"** — an assurance the data does not actually support.

---

## TASK 5 — tests, restart, verification

### Regression suite (isolated, no database, no network)

Run from the scrubbed sandbox cwd, 8 test files including the new one: **118 passed / 0 failed** in 6.70 s (was 98 before C10; the 20 new tests are `test_c10_vehicle_intel.py`). Coverage includes the key contract, the `DISTANCE_PATTERN`-in-SQL drift guard, `E7` odometer regression, severity ordering, `+05:00` on the wire, `device_id`/`name`/`limit` parameter binding, unknown-device `None`, the `tc_events`-failure degradation path (fleet facts survive an unreadable history table), route gating `401→200→404`, `422` for a non-numeric id, and `/api/fleet/fdb/alerts/nope` still `404`.

### Restart, exactly as the brief directs

```
stop_backend_auto.bat  →  supervisor: stopped pid 12248 / uvicorn: stopped pid 13456
start_backend_auto.bat →  detached via Win32_Process Create, ReturnValue=0 ProcessId=13684
chain: 13684 cmd → 13340 python → 9804 uvicorn, listener 127.0.0.1:3001 owned by PID 9804
backend_auto.log: 15:20:17 supervisor pid 5980
```

Caddy (`:::8000`, PID 2956) untouched. Every Python edit predates 15:20 (mtimes 15:09:14 / 15:09:38 / 15:11:29), so the running process is the code on disk; `static/` needed no restart, only the `?v=11.13` bump.

**Every portal session was destroyed by that restart**, by design — tokens live in an in-process `OrderedDict`. The C9 guard plus this phase's map-poller guard now turn that into a sign-in prompt instead of a stuck page. You will need to sign in again.

### Live verification matrix — `TOTAL PASS=46 FAIL=0`

Run against **both** `http://127.0.0.1:3001` and `http://127.0.0.1:8000` in one pass — 23 assertions each, identical results, and the figures quoted in the task sections above are from this final run. Credentials are read from the repo `.env` in-process; nothing is echoed, nothing is placed in a URL, and only counts/booleans are printed.

```
[PASS] unread-count gated: status=401 (401 proves the route exists)
[PASS] login: status=200 token_chars=43
[PASS] unread-count 200 + both spellings: body={"unread": 0, "count": 0}
[PASS] live 200 / every marker key / attributes decodable      (see TASK 2)
[PASS] intel x3 + 404 + 422                                    (see TASK 4)
[PASS] drivers envelope + row keys + available + registry      (see TASK 3)
[PASS] summary still 200: status=200 total=3241 online=93 moving=23   ← C8 regression
[PASS] portal shell served: status=200 bytes=351095
[PASS] script.js served: status=200 bytes=825852 guard_present=True
[PASS] health: db=connected traccar=connected
```

C8's dashboard is not regressed: `/api/analytics/summary` still answers with the nested `kpis` block.

### Logs and console

- `backend_uvicorn.err.log` after the restart: 2,525 bytes / 24 lines, `traceback=0 error=0 warning=0`, 14 `[ADMIN_UI]` lines (6 vehicle intel, 4 analytics summary, 2 login ok, 2 live vehicles).
- Browser network in the live page: the `unread-count` poll now returns **401** (unauthenticated tab) instead of 404, and **200** once authenticated. Console messages contain no new application errors — only the resource-level 401s of that unsigned tab.

### Method — and its limit, stated plainly

The brief asks me to "login to the Admin UI via your script (using `.env` credentials) and verify that the Live Map page loads". I did **not** drive an authenticated browser session. Two reasons:

1. My standing constraint is to log in programmatically and never type a credential into a tool argument. The HTTP half of that is what the 46-assertion matrix above is; a browser session needs the token *inside* the browser.
2. The obvious workaround — start a throwaway second backend with a test password — was rejected: `app.main.lifespan` creates `run_delete_sync_loop`, so a second instance would run a **mutating delete loop against production Traccar**. I will not start that.

What I did instead, and it is real but weaker: in the live portal tab (unauthenticated, `http://127.0.0.1:8000/`), the page's own top-level bindings (`authToken`, `map`, `markerClusterGroup`, `latestVehicles`) are reachable from `evaluate_script`, so I stubbed `window.fetch` to return clearly-labelled synthetic rows (`PROBE-*`, ids `9000xx`) and called the portal's real `updateVehicleMarkers()`, `loadDriversPage()` and `loadVehicleIntel()`, then read the resulting DOM/LayerGroup state. That proves the **renderers** honour the contracts. It does not prove that a signed-in human clicking through the sidebar sees it, and **no screenshot exists** — this browser reports `visibilityState=hidden`, a `0x0` viewport, and refuses capture (`NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`). A human pass on a visible tab is still the missing evidence.

---

## Remaining 404s for the next phase

Measured at runtime (both bases, identical):

```
404 /api/analytics/alerts
404 /api/fleet/fdb/alerts
404 /api/fleet/fdb/alerts/summary
404 /api/fleet/fdb/alerts/preferences
404 /api/v1/settings/alert-preferences
404 /api/v1/vehicles/vin/saved
404 /api/analytics/fuel/1
```

That list is what a logged-in session actually polled. The static inventory is the bigger and more useful picture: scanning the 216 `fetch(` sites in `script.js` for distinct `/api` paths gives **126 client paths, 8 routed, 118 unrouted**, plus **6 more built from variables** that the scan cannot see (`/api/v1/vehicles/positions` for trip replay at 6207, `/api/fleet/fdb/fdb-explorer` 7684, `/api/fleet/fdb/fuel-transactions` 7937, `/api/fleet/fdb/kemis-data` 8449, `/api/fleet/fdb/kemis-vehicle-mis/{vehicle}` 9039, `/api/maintenance/planner/scheduler/{tab}` 2126). So **~124 known-unrouted client paths**, grouped:

| Namespace | unrouted | what breaks |
|---|---|---|
| `/api/maintenance/*` | 61 | the entire Maintenance module (planner types/templates/rules/plans/scheduler, workshop jobs, technicians, inventory, reports, dashboards) |
| `/api/fleet/fdb/*` | 26 | the alert centre (list, summary, mark-read, dismiss, acknowledge, action, preferences, severity-context), FDB/KEMIS/fuel analytics, MIS generation |
| `/api/v1/*` | 22 | chat (`/chat/sessions`, `/stream`, …), driver jobs/routes/admin (`/driver/admin/jobs*`, `/driver/routes/{id}`, …), `sync/start`, `sync/status`, `scheduler/status`, `stats/summary`, `settings/alert-preferences`, the VIN suite (`/vehicles/vin/{vin}` GET/PUT, `/vin/{vin}/pin`, `/vin/saved`, `/vehicles/{id}/vin`, `PATCH /vehicles/{id}`), `vehicles/positions` |
| `/api/analytics/*` | 9 | driver analytics — these fire from the **Driver Intelligence** sidebar view, not from Intel: `initDriverView()` (10233) and `selectDriverVehicle()` (10284) call `/driver/{deviceId}` (10413), `/driver/by-name/{name}` (10466) and `/driver/search?q=` (10384); plus `/driver/summary/stats`, `/driver/leaderboard`, `/alerts`, `/overview`, `/fuel-prices`, `/fuel/organization/summary`, and `/fuel/{id}` (the Intel page's own 404, script.js:1534) |

Highest-value next phase, in my judgement: (1) the Driver Intelligence view's five `/api/analytics/driver/*` routes plus `/api/v1/vehicles/positions` (trip replay), because that module is one click from the two pages activated here and is entirely deaf today; (2) the alert centre, because it is the only thing standing between `unread-count` and a real number; (3) `PATCH /api/v1/vehicles/{id}` + the VIN routes, because the edit-vehicle and VIN-profile forms cannot save anything today. Maintenance is a separate product decision — 61 routes is not a fix, it is a module.

---

## Credential exposure found by the pre-publish leak scan (pre-existing — not introduced by C10)

The value-based `.env` scan I run before publishing anything flagged `ADMIN_UI_EMAIL` inside a *served* file. Following it produced three findings, all in the restored original UI files that C6 copied verbatim. **Nothing below was written by this phase, and no value is quoted here** — locations and metadata only.

| Where | What the served bytes contain | Reach |
|---|---|---|
| `static/script.js:7182-7191` | A "Demo Credentials Autofill Handler" that sets the login form's email field to a string literal **byte-identical to `ADMIN_UI_EMAIL`** in the repo `.env` (14 chars, one `@`), and the password field to the literal `admin` | **Dead code**: `grep -c demo-creds-btn static/index.html` = 0 — the button was removed in C8. The admin *account name* is still readable by anyone who fetches `/static/script.js`. The password literal is wrong (`ADMIN_UI_PASSWORD` is 24 chars), so this is a username disclosure, not a login |
| `static/index.html:2835-2838` | A visible **"Demo Accounts:"** card (Guide → Login article, nav button at 2776) listing two `account / password` pairs. One account name is byte-identical to `.env` **`PC12_API_USER` — the live Traccar API account** (22 chars). The other is a `gmail.com` demo address that is not any `.env` value. Both print the password as `admin` | **Rendered and served**: `curl http://127.0.0.1:8000/ \| grep -c "Demo Accounts"` = 1. This is the one to act on — it hands a real upstream account name to every portal visitor |
| `static/index.html:2619` | A "Traccar MySQL (PC12)" datasource card printing `<host>:3306` — the production WAN address in client-visible HTML — with a "Connected" badge | Also **stale by fact**: this backend reads PC12's PostgreSQL on 5432; the MySQL side has been frozen since 2026-07-16 (Wave 2A-C audit). The card asserts a connection the platform no longer relies on |

Checked and dismissed as non-secret: the other `.env` matches in these files are the word `traccar` (`DB_USER`, `DB_NAME`, `PC12_DB_USER`, `PC12_DB_NAME` all hold that well-known default) used as a *data-source label* in JS, and `localhost` (`QDRANT_HOST`) in a comment. **No `.env` password, token or key appears in any file this phase created or changed** — the six C10 files pass the value scan apart from those dictionary words, and `vehicle_intel.py`/`admin_ui.py`/the test file contain no `@`-bearing secret (the `@`s in `admin_ui.py` are FastAPI decorators).

**What I did not do:** I did not edit these three regions. Deleting them changes user-visible surfaces — a guide card and the login form's prefill — that no part of this brief asks me to touch, and my rule is to disclose and ask rather than silently rewrite the portal. On your word I will (a) delete the dead autofill handler, (b) strip the Demo Accounts card, (c) correct or drop the datasource card, bump to `?v=11.14`, and re-run the value scan to prove the strings are gone from disk and from what both servers deliver. **Independent of any edit:** `PC12_API_USER` must now be treated as public knowledge, so the credential rotation you already owe (the app DB password also authenticates as `postgres` over the WAN) should cover it too.

---

## Not verified, and what I deliberately did not touch

1. **No authenticated browser session** — see "Method". The sidebar clicks, the map as a human sees it, and the driver table with the real single row are unproven by pixels.
2. **`animateCounter` remains unverifiable here** (the C9 finding stands): five v2 counters are driven by `requestAnimationFrame`, which never ticks on a hidden `0x0` surface.
3. **Assignment cannot be exercised on real data**: `vehicle_registry` and `driver_vehicle_assignment` are empty, so `POST /api/v1/drivers/{id}/assign` has nothing to assign. Building the registry is the owner's operational step, not mine to invent.
4. **No fabricated telemetry.** No MD5-derived VIN/model, no demo driver, no test vehicle row, no invented fuel benchmark, and the intel `badge` only appears when a registry row genuinely exists.
5. **Frontend defects left alone** (each disclosed above, all outside C10's "activate these four modules" scope): `getVehicleStatus`'s alert-before-idle ordering (Idle permanently 0, ~1,040 false "alerts"), knots labelled km/h in the tooltip and detail panel, missing `#intel-fuel`/`#intel-category` elements, `openVehicleIntel()`'s silent return before `/live` populates, and `#kpi-idle-v2` still absent from `index.html`.
6. **The unread-count is a constant.** Nothing marks an alert read because nothing stores it. When the alert centre is built, this endpoint must be replaced, not left to rot.
7. **Every restart logs out every portal tab** — unchanged, by design; now handled instead of silent.
8. **No git baseline in this repo**; all six files above are uncommitted and, with no repository, unrevertable. The pre-C10 hashes are the rollback reference: `admin_ui.py` `1e580b4da11ea76f`, `main.py` `5c687e65d3ca969e`, `script.js` `37adf4d4139b7e14` / `?v=11.12`, and `vehicle_intel.py` / `test_c10_vehicle_intel.py` did not exist.
9. **Credential rotation is still owed** and unrelated to C10 (the app DB password also authenticates as the `postgres` superuser over the WAN). No portal credential is printed here; the login test read both values from `.env` in-process.
10. **Constraints honoured**: `ALLOW_UNVERIFIED_FALLBACK_WRITE` and `AUTO_DRIVER_MAPPING_ENABLED` untouched (both still `False`); `planner.db` untouched; PostgreSQL reads are SELECT-only against `public.tc_*`; no deletions, restores, remaps, re-keys, migrations; Traccar, Caddy, PostgreSQL and Git history unchanged; the only restart is the one this brief approves, via the two named scripts.
