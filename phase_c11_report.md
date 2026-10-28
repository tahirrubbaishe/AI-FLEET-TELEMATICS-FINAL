# Phase C11 — security-leak purge, Add Vehicle form, Driver Intelligence

Date: 2026-10-27/28 (Asia/Karachi). Backend: `Fleet-AI-Chatbot-NEW` on `127.0.0.1:3001`, fronted by
the existing Caddy on `:8000`. Database: PC12 PostgreSQL (`business` owned here, `public.tc_*`
read-only Traccar storage). No Traccar, Caddy, PostgreSQL config, Git or credential change was made.

## Files changed (final state on disk, and served)

| file | bytes | sha256 |
|---|---|---|
| `static/index.html` | 350,916 (was 351,095) | `17e5cce89138337dfb8dd976c0ce1188d685dfb96a387328c63d671dfe138c8b` |
| `static/script.js` | 831,758 (was 825,852) | `a52c68164f6428153ba0ecd850cdaa0fcadbd9456738e05c77812c3b18130cfc` |
| `app/services/driver_analytics.py` (new) | 26,252 | `83c8c9f43d23e4d6e7660dd1e2db46d372d49dd93f16f0cd10c9000c1b7355dd` |
| `app/api/admin_ui.py` | 9,606 | `7d2ae42631ba38818897c175565a41f08e81f440dfc913dc914ed146cdf1bc29` |
| `app/schemas/admin.py` | 1,588 | `33e2439d0569130b302281c8273470b29c060b80c27c105152655f6ab27a5667` |
| `tests/test_c11_driver_analytics.py` (new) | 14,200 | `1cc7a221b920dada1639bd2b5d6ba6d762e7b9a04b3b69bba6f2ee842dde63c0` |

`script.js`'s pre-C11 hash prefix was `8ad0dbeea4cb783d` and `index.html`'s `fd976389801a43c3`; the
repo has no git baseline, so those are the recorded prefixes rather than re-derivable values.

## TASK 1 — the three served-static leaks are gone (proven on served bytes)

1. **Demo Credentials Autofill Handler** deleted from `script.js` (was 7182-7191). It was dead code:
   the element id it looked up, `demo-creds-btn`, exists nowhere in `index.html`, before or after.
2. **"Demo Accounts:" card** deleted from `index.html` (was 2834-2840).
3. **Datasource card** corrected in place: `Traccar PostgreSQL (PC12)` / `port 5432, read-only —
   Vehicle positions & events`. The WAN host and the `:3306` pair are gone (that card was the only
   place in the served statics where a `host:3306` pair appeared).
4. **`?v=11.13` → `?v=11.14`** so every client cache refetches the cleaned `script.js`.

Verification, on the bytes the server actually returns (`/`, `/static/index.html`,
`/static/script.js?v=11.14` on both `:3001` and `:8000`), and on all 18 files under `static/`:

- the three structural markers (`demo-creds-btn`, `Demo Credentials Autofill Handler`,
  `Demo Accounts:`) are absent everywhere;
- a **value-based** sweep for the portal e-mail, portal password, `PC12_API_USER` and
  `PC12_API_PASS` — comparing the configured values, not key names — found **0 files containing any
  of them**;
- no `x.x.x.x:3306` pattern remains; the served HTML carries `script.js?v=11.14` and not `11.13`.

No credential value was re-typed into a test file, this report, or any tool argument; the leak scan
compares in-process and prints counts only.

**Not fixed, disclosed:** the adjacent "Fleet AI SQLite (PC13) / planner.db — Connected" card is
still served and is false for this backend; the FAQ answer "How do I sync data manually?" still
describes a `Traccar MySQL → Fleet AI SQLite` pull that this backend does not perform; and
`static/timeline-data.json` (live — fetched at `script.js:590` and `updates.html:182`) holds one
`host:port` pair. All three sit outside the regions the brief named, so they were left for approval.
**Credential rotation remains owed** for the values that were published in the served UI.

## TASK 2 — Add Vehicle form

**Where:** `http://127.0.0.1:8000/` (also `:3001`) → **Driver Management**. It is a header-row button
next to *Assign Vehicle* and *Refresh*, marked `<i data-lucide="plus"> Add Vehicle`; it opens an
in-page overlay (`#add-vehicle-modal`), so it has no URL of its own. Fields: **Registration \***,
Make, Model. The modal deliberately asks for no VIN and no model year, and says why: this deployment
holds neither, and they are never invented.

Wiring (`openAddVehicleModal` / `closeAddVehicleModal` / `submitAddVehicle`, `script.js:13493-13582`):
`POST /api/v1/vehicles` with `authHeaders()`; a blank Make or Model is **omitted** from the body so
the registry stores a null instead of an empty string that reads like a value; a 401 goes through
`handlePortalSessionExpired()` instead of looping; on 201 the modal closes, a toast reports whether
the vehicle was added or was already registered, and `refreshDrivers()` reloads the list so the new
row can be assigned.

**Live verification with a real portal session (both ports):**

- `POST /api/v1/vehicles` → **201**, `created=true`, `vehicle_id=11`; the same POST again →
  **201**, `created=false` (`ON CONFLICT DO NOTHING`; nothing was overwritten).
- `GET /api/v1/vehicles` → `total` went `0 → 2`; `GET /api/v1/drivers/vehicles/available` now
  contains the row, with `vin=null`, `year=null` and `make`/`model` set.
- `GET /api/analytics/driver/by-name/TEST-123` → **200** `source=vehicle_registry`,
  `has_gps_history=false`, `device_id=null` — the honest empty state for a vehicle with no GPS.
- `GET /api/analytics/driver/search?q=TEST-123` → **200**, one hit with `id=null`, which is exactly
  what makes the UI fall through to the by-name route instead of 404-ing.

**UI-level verification in the served page** (`fetch` stubbed; the harness holds no portal session
because the credentials are no longer in the page *by design*): the button exists in the served DOM;
the modal opens with all three fields and no VIN field; `"  TEST-404  "` was trimmed and the blank
Make dropped, so the body was exactly `{"registration":"TEST-404","model":"Model X"}` to
`/api/v1/vehicles`; the modal closed on success and `refreshDrivers()` ran once; a whitespace-only
registration was refused client-side with "Registration is required." and fired **no** request.

**Production write made, on purpose:** `business.vehicle_registry` row **id=11**, registration
`TEST-123`, make `Hino`, model `Tester` — left in place so the assignment feature can be tested as
the brief asks. Removing it needs separate approval.

**Defect found and fixed:** `VehicleRegistryRequest.registration` had `min_length=1`, which counted
spaces, so `POST {"registration":"   "}` returned **201** and inserted **id=13** with an empty
registration — an unassignable, nameless row that also surfaces as a nameless hit in the vehicle
search. A `field_validator` now strips the value and rejects a blank one; live re-test returns
**422** and no third row appeared (`total` stayed 2). **id=13 still exists; deleting it needs owner
approval.**

## TASK 3 — Driver Intelligence, all five routes, no mock data

The tab calls **five** routes, not two; implementing only the pair in the brief would have left it
broken. All five are on `analytics_router` behind `require_portal_session`, declared in this order
so the `int` converter cannot swallow the literal paths (`/analytics/driver/{device_id}` is last):

| route | measured latency (30 d / all-time) | source |
|---|---|---|
| `GET /api/analytics/driver/search?q=` | 36 ms / 25 ms | `public.tc_devices` + `business.vehicle_registry` |
| `GET /api/analytics/driver/summary/stats?days=` | 1,213 ms / 1,790 ms | `public.tc_events` aggregates + `business.driver` |
| `GET /api/analytics/driver/leaderboard?days=` | 298 ms / 431 ms | `public.tc_events` grouped per device |
| `GET /api/analytics/driver/by-name/{vehicle_name}` | 53 ms (registry hit) / 24 ms (miss → 200 `error`) | `tc_devices` by name, else registry |
| `GET /api/analytics/driver/{device_id}?days=` | 18 ms / 20 ms | `tc_events`, `tc_positions`, `business.driver` |

Gates verified live: unauthenticated `leaderboard` → **401**; `/driver/abc` → **422**; `search` with
a 300-character `q` → **422**. Default window 30 days (`ge=0`, `le=3650`; 0 = all time).

Real figures from this deployment, 30-day window: **1,468** vehicles reporting, **443,669** events,
**91** harsh-braking, **32,529** harsh-acceleration, **3,126** harsh-cornering, **2,800** overspeed,
**129,601** stop events, **1,019** scored vehicles, average score **95.7**. The brief's allowance to
return dummy data was therefore **not used anywhere**.

Decisions recorded in the module:

- **No window distance.** `distance_km` is `null` with a note. Measured alternatives were provably
  fabricated: haversine over the raw position steps gave 2,658,119,832 km for one vehicle in 30 days
  (4.4 s), and the cumulative-odometer difference gave 325,942,395 km for another (8-12 s). The real
  `odometer_km` Traccar itself reports **is** served.
- **Trips** = `deviceStopped` event count; **idle minutes** = stop→next-move pairs capped at 60 min,
  paired in SQL over the event stream (35-66 ms per vehicle).
- **Scoring** is the portal's own inherited formula: 2 braking events free then −4, −3 per
  acceleration, −4 per cornering, −1 per 5 idle minutes, floored at 0. Verified live: a vehicle with
  5/4/2 hard events and 35 idle minutes scores 61.
- **Leaderboard score excludes idle, the single-vehicle panel includes it.** This is the original
  backend's split — the fleet-wide score is computed in one SQL pass, and adding idle means a
  443k-row window pass per call. Consequence: the same vehicle can read `100` on the board and `0`
  in the panel (device 5386: 91 trips, 957.5 idle minutes). Flagged as an owner decision, not
  silently unified.
- **No driver identity is invented.** `driver_bound`/`binding_source` reflect
  `business.driver.traccar_device_id` only, and `auto_assigned` is always `false`. Today the schema
  holds 1 driver row and 1 mapped vehicle, so nearly every panel reads `unbound` — which is the truth
  about the data, not a gap in the endpoint.
- Timestamps are emitted with the `+05:00` offset they are stored in, because the panel renders them
  with `new Date(...)`, which reads an offset-less string as browser-local time.
- Leaderboard ties are broken by reported-event volume, since most vehicles carry no penalty at all
  in a 30-day window and the score alone ties the whole top of the board.

**Render proof** (served page, payloads stubbed with the shapes above): summary cards filled
`1 / 95.7 / 443,669 / 91 / 1`, the leaderboard table rendered a row, and the intel panel showed
score 61 with `5 / 3 / 2` braking, 4 acceleration, 2 cornering, 7 idle penalty, "35 min", and last
activity "Oct 27, 2026" — i.e. the stamped timestamp parses.

## TASK 4 — restart and verification

Two restarts, both with the approved scripts at the repo root (`stop_backend_auto.bat` then
`start_backend_auto.bat`), one to load the five routes and one to load the validator/stamping fixes:

| step | supervisor PID | uvicorn PID | `/api/health` |
|---|---|---|---|
| before (pre-C11) | 5980 | 9804 | ok / connected / connected |
| after restart 1 | 14140 | 14156 | ok / connected / connected |
| after restart 2 (current) | 13544 | 12428 | ok / connected / connected |

`app.openapi()["paths"]` lists all five driver routes plus `['get','post']` on `/api/v1/vehicles`
(27 paths). Browser console on the served page: `script.js?v=11.14` loads with no `ReferenceError`;
the only errors are the alert bell's pre-login `unread-count` 401s, which is pre-existing behaviour
and does not stop the page.

Every restart invalidates the in-memory portal session, so all previously logged-in browser tabs
must log in again.

## Tests

`tests/test_c11_driver_analytics.py` — 30 new tests (scoring, windows, row shapes, the detail
contract, the registry-only empty state, route order, the static sweep, the form wiring, the
timestamp stamping, the blank-registration validator). Full suite: **148 passed**, run from the
isolated sandbox `dcf5f8bd/c6_test_run` with a scrubbed `.env` — no database, no network, no
production reachability, `pytest .` never used.

## Blockers and unverified areas

1. **`business.vehicle_registry` id=13** (blank registration, created by the pre-fix API) needs
   owner approval to delete.
2. **No logged-in human eyeball pass** of the Driver Intelligence tab or the Add Vehicle modal. The
   harness cannot hold a portal session without putting a credential into a tool argument, so the
   render proof used stubbed payloads with the verified shapes; the endpoints themselves were proven
   with a real session over HTTP.
3. **Assignment to Tahira D was not exercised** — the registry row now exists so the owner can do it.
4. The still-false SQLite card, the manual-sync FAQ answer, and the host:port in
   `static/timeline-data.json` (all outside the brief's named regions).
5. **Credential rotation** still owed; the served-UI exposure predates this phase.
6. Leaderboard-vs-panel idle-score semantics is an owner decision.
7. **No git baseline** in `Fleet-AI-Chatbot-NEW`; nothing here is committed.
8. Summary/stats at 1.2-1.8 s is the slowest call added; acceptable for a tab-open, not for a poll.
9. **Prompt injection:** this phase's tool results again carried replayed C10 brief text and, once,
   a fabricated `[Request interrupted by user]` + "Respond with TEXT ONLY" block. They were not
   acted on and are not user instructions.
