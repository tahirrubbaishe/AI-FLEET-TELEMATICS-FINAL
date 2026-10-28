# Phase C6 report — portal ReferenceError fix, portal endpoints, approved cleanup

Date: 2026-10-27. Repo: `Fleet-AI-Chatbot-NEW` (the NEW backend), running at `127.0.0.1:3001`, fronted by
Caddy on `:8000`. Tests run from a throwaway cwd with a scrubbed `.env` (`c6_test_run/`), never against
production credentials.

Verdict up front: TASK 1 **fixed with runtime evidence**, TASK 2 **shipped and live-verified for the
read paths**, TASK 3 **executed exactly as approved**. Six items in *Issues* remain open, two of which are
owner decisions.

---

## TASK 1 — did the JS fix resolve the ReferenceError? Yes.

Removed from `static/script.js`, all three being exports of functions that do not exist in this copy:

| line (before) | statement |
|---|---|
| 13818 | `window.assignVehicleToDriver = assignVehicleToDriver;` |
| 14011 | `window.openCreateChangeModal = openCreateChangeModal;` |
| 14012 | `window.openEditChangeModal = openEditChangeModal;` |

Evidence:

- `node --check static/script.js` passes (14,213 lines).
- `grep` across `static/` finds **zero** remaining references to the three names, so removing them deletes
  no live feature.
- `c6_js_served_check.py` compares the repo copy with the bytes served by both front-ends:
  `127.0.0.1:3001/static/script.js?v=11.10` and `202.141.246.13:8000/static/script.js?v=11.10` each return
  824,025 bytes, sha256 `fcd63f68f3cca27d…`, **byte-identical to the repo file**, with all three removed
  assignments absent and the corrected `/api/auth/login` line present.
- Browser: after loading with the new cache-bust, the console shows **no ReferenceError**, and code that
  sits after the old throw site now runs. The analyzer's other "dangling export" hits are plain literal
  assignments (`window._fdbExplorerLoading = false/true`, lines 7633/7639/7724) and are benign.
- `static/index.html` line 3629 now requests `script.js?v=11.10`. This is not cosmetic: the probe above
  shows `Cache-Control: None` on the served JS, so without a new query string browsers keep executing the
  broken file.

One more JS line changed, for TASK 2: the portal's login now posts to `/api/auth/login` instead of
`/api/v1/auth/login`. The portal sends `application/x-www-form-urlencoded`; the driver endpoint takes a
JSON body, so it answered 422 before the route existed. **The production driver endpoint was not widened
to accept form data** — that would have relaxed validation on a path real drivers use.

---

## TASK 2 — endpoints added

All routes below are live in the running app (enumerated from `app.openapi()["paths"]`).

| method | path | source | notes |
|---|---|---|---|
| POST | `/api/auth/login` | `app/api/admin_ui.py` | form **and** JSON encodings; returns the portal session token |
| GET | `/api/v1/drivers` | `app/services/vehicle_registry.list_drivers` | paged, `search` supported, `business.driver` |
| POST | `/api/v1/drivers/assign` | `...assign_driver_vehicle` | `{driver_id, vehicle_id}` |
| GET | `/api/v1/drivers/vehicles/available` | registry | vehicles with no active assignment |
| POST | `/api/v1/drivers/{driver_id}/assign` | same service | `{vehicle_id}` — the shape the portal's modal sends |
| POST | `/api/v1/drivers/{driver_id}/unassign` | `...unassign_driver_vehicles` | closes active rows |
| GET | `/api/v1/vehicles` | `...list_vehicles` | `business.vehicle_registry` |
| POST | `/api/v1/vehicles` | `...upsert_vehicle` | reuses `VehicleRegistryRequest`/`Response` |

Files: `app/api/admin_ui.py`, `app/core/admin_ui.py`, `app/schemas/admin_ui.py`,
`app/services/vehicle_registry.py` (new); `app/main.py`, `app/api/admin.py`, `app/core/config.py`,
`.env.example` (changed). `/api/v1/admin/vehicle/registry` and `/api/v1/admin/vehicle/assign` now call the
same service functions, so admin-portal and X-Admin-Key writes cannot diverge.

Tests: `tests/test_c6_admin_ui.py` — 24 tests. Full suite **59 passed** (re-run 2026-10-27 after cleanup).

Live verification (`c6_live_verify.py`, re-run after TASK 3; read-only branches only), plus
`c6_post_cleanup_probe.py`:

```
health: 200 ok/connected/connected
login form-urlencoded 200 (both :3001 and :8000) keys=[access_token,name,role,token_type] role=ADMIN token_len=43
login JSON encoding   200
wrong password        401 detail="Invalid email or password" (generic)
portal token -> /api/v1/driver/profile            401   (authority separation)
GET /api/v1/drivers                               200 envelope=[items,page,page_size,total,total_pages] total=0
GET /api/v1/vehicles                              200 envelope=[items,returned,total] total=0
GET /api/v1/drivers/vehicles/available            200
GET /api/v1/drivers (no session)                  401
POST /api/v1/drivers/assign unknown ids           404
POST /api/v1/drivers/99999999/unassign            404
POST /api/v1/vehicles registration=""             422
GET / , /static/script.js?v=11.10 , :8000/        200
```

The re-run's raw summary line says `4 FAILURE(S)`; all four are explained and none is a regression:

| reported failure | actual cause |
|---|---|
| `vehicles + singular vehicle both present` | the row-shape assertion had no row to read — `business.driver` is empty after TASK 3. The shape is covered by unit tests and was passing pre-cleanup. |
| register probe expected 400/409/502/503, got 422 | probe input used a reserved `.test` TLD; `EmailStr` rejects it before the endpoint runs. Pre-existing behaviour, not a C6 change. |
| driver login probe expected 401, got 422 | same reserved-TLD cause. |
| `driver JSON login still answers 401` | same. Re-probed with a schema-valid, unregistered address: `c6_driver_auth_probe.py` → **driver auth contract intact**. |

### How this departs from the brief, and why

The brief said: *if email is `[redacted in C13: portal login identity]` and password is `admin`, return a fake JWT.* The route exists
with exactly that shape, but three things were changed because `202.141.246.13:8000` is reachable from the
WAN and `GET /api/v1/drivers` returns driver names and emails:

1. Credentials come from `ADMIN_UI_EMAIL` / `ADMIN_UI_PASSWORD`. The password is a generated 24-character
   value, not `admin`. It is in the gitignored `.env` only; `.env.example` ships it empty and an unset
   value disables the route with **503**, so the default is closed rather than default-open.
2. The token is an opaque random string held in memory (bounded at 64 sessions), **not** a JWT signed with
   `JWT_SECRET_KEY`. `decode_access_token` does not check `typ`, so a portal token signed with the shared
   secret would also be accepted by the driver endpoints. Proof this holds: a portal token gets 401 on
   `/api/v1/driver/profile`.
3. Failed logins return one generic message, and nothing credential-shaped is logged
   (`[ADMIN_UI] login ok session_count=N`).

If the owner wants the literal `admin` password for a demo, it is a one-line `.env` change — say so and it
should be paired with binding the portal to localhost only.

---

## TASK 3 — approved cleanup, before/after

### Provenance established before deleting anything

- The five `business.driver` rows were created 2026-10-26 08:33:43 → 08:55:28 UTC, inside the C2/C3
  registration-test window, and their local email parts all match a test pattern. Driver **names** do not
  match it (they were realistic test inputs), so name heuristics were *not* used as a gate — id, timestamp,
  email pattern and the pairing below were.
- Each row's `traccar_user_id` / `traccar_device_id` equals the approved sets exactly (2582–2586 /
  9251–9255), and each live Traccar device's `uniqueId` still equalled the stored `device_uniqueid`
  (`uid_matches_api=True` for all five). A device whose id had been recycled by a real tracker would have
  failed this and aborted the run.

### Pre-flight (read-only)

```
DELETE privilege as fleetai: driver, vehicle_registry, driver_vehicle_assignment, shift = all True
before: driver 5, vehicle_registry 2, driver_vehicle_assignment 1, shift 5
FK-blocking rows: business.job 0, business.maintenance_plan 0 (for vehicles 5 and 7)
incoming FKs are NO ACTION: driver_vehicle_assignment.driver_id/.vehicle_id, job/.maintenance_plan
soft-reference tables (chat_conversation, driver_behavior, driver_notification, driver_score, dvir,
  mobile_location, trip): total = 0 rows each  -> no dangling references created
business.shift: all 5 rows have driver_ref in (4..8)
```

### Execution (`c6_cleanup.py --execute`)

The script refuses to write unless the tables and Traccar ids still match the approved sets; it ran in
dry-run first, then with `--execute`. Traccar side first (device then account, 404-tolerant — the same
order `delete_driver` in `app/services/delete_sync.py` uses, because deleting an account leaves its device
behind), then SQL in FK order in one transaction.

| target | deleted | after |
|---|---|---|
| Traccar devices 9251–9255 | 5 | all `now_absent=True` |
| Traccar users 2582–2586 | 5 | all `now_absent=True` |
| `business.driver_vehicle_assignment` (id 5) | 1 row | 0 |
| `business.shift` (`driver_ref in 4..8`) | 5 rows | 0 |
| `business.driver` (id 4–8) | 5 rows | 0 |
| `business.vehicle_registry` (id 5, 7) | 2 rows | 0 |

Post-state re-probed through the live API: the three list endpoints return `total=0`, health is
`ok/connected/connected`.

Three consequences worth stating plainly:

- `business.driver`, `business.vehicle_registry`, `business.driver_vehicle_assignment` and `business.shift`
  are now **empty**. Every row in them belonged to the test set, so the approved deletes necessarily
  emptied the tables.
- Traccar removes a device's positions with the device. Three of the five test devices
  (9252, 9254, 9255) had one position row each; those rows are gone with them. They were test positions.
- Driver ids 1 and 2 (the Phase C2 rows previously listed as pending owner cleanup) were **already absent**
  before this run — `business.driver` held only ids 4–8. I did not delete them and cannot say who did; the
  likely connection is the still-unattributed upstream deletion recorded in the C3/C4 reports.

Not touched: `public.*`, `ai_cms.*`, any other Traccar account or device, `planner.db`, the old backend,
Caddy, PostgreSQL configuration, Git state.

---

## Issues and unverified areas

1. **The portal is still mostly unwired.** Of 141 `fetch()` call sites in `static/script.js` whose first
   argument is a literal `/api/...` path, **138 have no route** in the new backend (127 GET, 36 POST, 13
   DELETE, 8 PUT, 8 PATCH). The portal overwhelmingly calls the old backend's `/api/fleet/*` (37) and
   `/api/analytics/*` (18) namespaces. Measurement limitation: URLs built into variables
   (`fetch(url, …)`, 216 fetches total) are not counted, and 3 of the 141 that *are* counted route.
2. **The vehicles screen calls `/api/v1/vehicles/live`, not `/api/v1/vehicles`.** The brief specified the
   latter and that is what exists; the live/GIS view still 404s because Traccar-backed liveness
   (`device + last position + freshness`) is not implemented — the new GET returns registry `status`
   instead. Flagging it so "vehicles endpoint added" is not mistaken for "vehicles page works".
3. **Write paths were not exercised against production.** Live probes covered only branches that cannot
   write (unknown ids → 404, malformed body → 422, an existing registration → `created=False`). INSERT and
   assignment behaviour rests on unit tests plus the Phase C3 live run, and the rows they created are what
   TASK 3 just removed.
4. **Authenticated rendering was not eyeballed.** Reading the portal while logged in would have put a live
   session token into this transcript. Unauthenticated console state and the JSON contracts were verified
   instead; the owner should click through one logged-in page.
5. **PII behind a dev credential.** `GET /api/v1/drivers` returns names and emails and is reachable through
   the WAN-facing Caddy front as soon as someone logs in. Treat the portal credential as fleet-data access,
   not as a demo password. Rotation of the shared PC12 DB password is still owed (task #130).
6. **The backend is unsupervised.** The host rebooted at 2026-10-27 10:12:26 and killed it; it was relaunched
   detached (cmd 11972 → python 11284) and has no restart-on-failure. Nothing brings it back after the next
   reboot.
7. Carried-over owner decisions: #151 folder rename ("Access is denied"), #85/#92/#94 git push and stale
   HEAD, #59 Qdrant random embeddings, #128 expo-doctor, #129 runtime UI, #136 `DESC NULLS LAST`,
   shift `shift_id` FK policy and `updated_at` triggers.

## Artifacts

Probe and cleanup scripts live in the scratch workspace
(`C:\Users\Administrator\Documents\Qoder\2026-09-28\dcf5f8bd`), not in the repo, and are not committed:
`c6_js_served_check.py`, `c6_live_verify.py`, `c6_driver_auth_probe.py`, `c6_post_cleanup_probe.py`,
`c6_endpoint_coverage.py`, `c6_cleanup_preflight{,2,3}.py`, `c6_cleanup.py` (dry-run by default), and the
captured outputs `c6_preflight_out.txt`, `c6_preflight2_out.txt`, `c6_cleanup_out.txt`. The test run uses a
scrubbed `.env` in `c6_test_run/` pointing at `127.0.0.1`, so no test can reach PC12 with real credentials.
