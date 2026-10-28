# Phase C8 — Dashboard analytics + login text fix

Date: 2026-10-27 (Asia/Karachi). Backend: Fleet-AI-Chatbot-NEW on 127.0.0.1:3001, fronted by Caddy :8000.

## Files touched

| File | Change | sha256 (first 12) |
| --- | --- | --- |
| `app/services/analytics_summary.py` | new — all four aggregate queries + payload builder | `501e1d124434` |
| `app/api/admin_ui.py` | added `analytics_router` + `GET /analytics/summary` | `1e580b4da11e` |
| `app/main.py` | `include_router(analytics_router, prefix="/api")` | `5c687e65d3ca` |
| `static/index.html` | deleted the DEMO ACCESS block (former lines 101-109) | `65f07c7fd563` |
| `tests/test_c8_analytics_summary.py` | new — 21 tests | `36491086476f` |

Nothing else was modified. No PostgreSQL, Traccar, Caddy, planner.db or Git change. All reads are
SELECT-only against Traccar-owned `public.tc_devices / tc_positions / tc_events` plus
`business.driver`.

## TASK 1 — `GET /api/analytics/summary`

The brief listed four keys and said "check static/script.js ... but usually". `loadDashboardData()`
reads a nested `kpis` object, not flat keys, so the response carries both. Shape (values are
placeholders, one entry each):

```json
{
  "kpis": {
    "total": 0, "active": 0, "online": 0, "moving": 0, "idle": 0, "stationary": 0,
    "stale": 0, "offline": 0, "overspeed": 0, "completedToday": 0, "totalDistanceKm": 0.0
  },
  "securityStats": { "tamper": 0, "geofence": 0, "movement": 0 },
  "recent_events": [
    { "id": 0, "type": "deviceOverspeed", "vehicle": "…", "vehicleName": "…",
      "device_id": 0, "unique_id": "…",
      "time": "2026-10-27 13:25:05", "eventTime": "2026-10-27T13:25:05+05:00" }
  ],
  "recentEvents": [ "same array, second key" ],
  "total_vehicles": 0, "active_vehicles": 0, "total_drivers": 0, "active_drivers": 0,
  "generatedAt": "2026-10-27T13:55:46+05:00"
}
```

Key-by-key, from the call sites in `script.js`:

- `kpis.total` / `total_vehicles` — `count(*) from tc_devices where disabled=false` (`updateExecutiveDashboard` falls back to `total_vehicles`).
- `kpis.active`, `kpis.online` — same table with `lastupdate > Karachi now - 10 min`. The brief asked for a 10-minute freshness window; the client's own `getVehicleStatus()` also uses 10 minutes, so the card and the vehicle grid cannot disagree.
- `kpis.moving` / `kpis.idle` — fresh rows split on `speed > 2` kn, the client's threshold again.
- `kpis.stale` / `kpis.offline` — the complement. `active + offline == total` exactly, and `moving + idle == active` (both asserted in tests).
- `kpis.overspeed`, `securityStats`, `completedToday` — `tc_events` over 24 h. `completedToday` counts `deviceStopped` since Karachi midnight.
- `kpis.totalDistanceKm` — sum of `totalDistance` from each device's latest position, metres → km.
- `recent_events` / `recentEvents` — 10 newest events; both spellings because the dashboard reads `summaryData.recent_events` while other views read `recentEvents`.
- `total_drivers` / `active_drivers` — `business.driver`, per the brief. No UI element reads them today.

Deliberate differences from the brief's example: the four flat keys are kept **and** the nested
`kpis`/`securityStats`/`recent_events` blocks the UI actually consumes are added. A response with
only the brief's four numbers would still leave every card at zero.

Route is portal-gated (`require_portal_session`), same as every other data route: unauthenticated
returns 401, not fleet counts.

## TASK 2 — DEMO ACCESS text

Removed the whole block from `static/index.html` — the `demo-access-card` div with id
`demo-creds-btn`, its `DEMO ACCESS` header, the fake `<email> / <password>` credential line and the
"Valid for all fleet intelligence modules" sub-line. The fake line is not repeated here because its
text collides with a real value in `.env`; the counts below prove it is gone.

Proof, on the HTML the server is serving right now (both :3001 and :8000):

```
GET / -> 200, 351095 bytes
  "demo-access" occurrences: 0
  occurrences of the fake login string (domain part, which is also a real value): 0
live DOM (browser): demoCardPresent=false, demo-class refs=0, fake-string refs=0
```

`<div>` balance is unchanged relative to the untouched copy (my block removed 4 opens and 4
closes). The `script.js` autofill handler is `if (demoCredsBtn)`-guarded, so it is inert; no JS,
CSS or i18n edit was needed, and `?v=11.10` was not bumped because `/` is served
`no-store` and `script.js` is unchanged.

## TASK 3 — restart and verification

Restart was done exactly as approved: `stop_backend_auto.bat`, then `start_backend_auto.bat`
launched detached (a non-detached child is reaped with the tool session; Win32_Process.Create
parents it to WmiPrvSE instead).

```
stop: supervisor pid 11308 stopped, uvicorn pid 13532 stopped, :3001 released
start: cmd 7944 -> supervisor powershell 8728 -> uvicorn python 4740 LISTENING 127.0.0.1:3001
Caddy pid 2956 (:8000) untouched the whole time
```

Authenticated checks, run against **both** `127.0.0.1:3001` and Caddy `127.0.0.1:8000` — all PASS,
identical results:

| Check | :3001 | :8000 |
| --- | --- | --- |
| `GET /api/analytics/summary` with no token | 401 | 401 |
| `POST /api/auth/login` with the real `.env` credentials | 200, session issued | 200 |
| `GET /api/analytics/summary` | 200, 4420 bytes, 0.51 s | 200, 0.43 s |
| required top-level keys / `kpis` keys | all present | all present |
| `moving+idle==active`, `active+offline==total` | holds | holds |
| flat keys agree with `kpis` | holds | holds |
| `eventTime` carries `+05:00` | yes (20 fields) | yes |
| `GET /api/v1/vehicles/live?limit=5000` | 200, 3241 vehicles | 200 |
| `GET /api/health` | 200, `database=connected` | 200 |
| `GET /` demo-text counts | 0 / 0 | 0 / 0 |

Live numbers measured at 13:55:46 Karachi:

```
total=3241  active/online=87  moving=25  idle=62  stale/offline=3154
overspeed=33  completedToday=507  totalDistanceKm=330,748,031.63
securityStats={tamper: 0, geofence: 0, movement: 949}
total_drivers=1  active_drivers=1  recentEvents=10
```

Tests: `98 passed in 6.51s` across the 7 test files of this repo, 21 of them new for C8, run from
the throwaway sandbox cwd so nothing can open a production database. The C8 tests pin the JS key
set, the KPI partition, the idle/offline separation, the km conversion, the `+05:00` wire format,
the bind parameters, the degraded path when the event table is unreadable, the 401/200 route
behaviour, and that the new mount did not shadow `/api/v1`.

Logs after restart and after the traffic above: `backend_uvicorn.out.log` 55 lines,
`backend_uvicorn.err.log` 16 lines, zero `Traceback`/`ERROR`/`ModuleNotFoundError`/port-conflict
markers. Lines containing an address were counted, never printed.

Browser (`http://127.0.0.1:8000/`): the login view renders, DOM confirms the demo card is gone,
and the console shows no script error — only three 404 notices for
`/api/fleet/fdb/alerts/unread-count`, which is polled and still unimplemented (see below).

## Two defects a dry run caught before shipping

1. **`totalDistance` in Java scientific notation.** Traccar writes the attribute blob as unquoted
   JSON numbers, and values ≥ 1e7 come out as `1.8979518448699847E7`. A `[0-9.]+` capture silently
   returned the mantissa only, so fleet distance read **572,458 km instead of 330,747,864 km**
   (~578× low) with no error anywhere. Fixed with a pattern that accepts an optional exponent, and
   the regex is now interpolated into the SQL text so the query and its tests cannot drift.
   Re-check: SQL sum 330,747,916.81 km vs parsed 330,747,916.86 km, identical to the cent.
2. **`idle` vs `offline`.** The original backend filed offline devices under `idle` and pinned
   `stale` to 0, so the Offline card could never show a non-zero value. They are kept apart here.

Also found while cross-checking: this deployment emits overspeed as `type='alarm'` with
`attributes.alarm='overspeed'`, not as `deviceOverspeed`. That is mapped to the canonical
`deviceOverspeed` id (Traccar's own value, not invented) so the overspeed KPI, the alert filter and
the eco-score all see it. Freshness-to-freshness reconciliation against the client's own
`getVehicleStatus` rule: SQL 83 online vs client 82, 25 moving both, offline −1 — the delta is live
churn between the two reads, not a logic difference.

## Known UI-side artefacts I did not change

- `loadDashboardData` does `k.moving = moving || raw.active` while `/api/v1/stats/summary` 404s, so
  the *legacy* `kpi-moving` element shows the online count. The v2 cards (`kpi-moving-v2`) are
  correct. A one-line JS change would fix it; the brief did not ask for a JS edit, so I left it.
- `updateStatusDonutV2` plots `online + moving + idle + offline`, but `online` already contains
  `moving + idle`, so the donut slices overshoot the total for any correct data. Pre-existing.
- `totalDistanceKm` is a cumulative odometer sum, not a daily figure.
- Roughly 0.8 s of PC12 query time per call, and the dashboard polls every 15 s. It holds up
  (0.43-0.51 s end-to-end) but that is one request per portal tab per 15 s.

## Blockers and things NOT verified — read this before calling C8 done

1. **The authenticated dashboard was never rendered in a browser.** I verified login and the whole
   request path over HTTP with the real credentials, but I did not type the password into the
   running portal, because doing so would put a credential in the tool transcript. What I did
   instead: walked the exact URLs the dashboard fires, and read every property `loadDashboardData`
   and `updateExecutiveDashboard` touch against the live payload — all are optional-chained with
   `|| 0` fallbacks and all are present. That is strong evidence the `throw` that killed the view is
   gone; it is not an eyeballed screenshot. The screenshot itself also failed here: the in-app
   browser reports `NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`, so I have no image at all. If you want
   visual sign-off, log in yourself at `http://127.0.0.1:8000/` and watch the console.
2. **Endpoints still 404** that the portal calls: `/api/v1/stats/summary`,
   `/api/v1/settings/alert-preferences`, `/api/analytics/alerts`,
   `/api/fleet/fdb/alerts/unread-count`, `/api/fleet/fdb/alerts/summary`,
   `/api/v1/scheduler/status`, `/api/analytics/fuel-prices`,
   `/api/analytics/driver/summary/stats`. Every one is inside a `try/catch` or a `.catch()`, so
   none of them throws the dashboard — but alert preferences will not persist and the notification
   badge stays at zero. Not in this brief; needs a separate decision.
3. **The restart logged everyone out.** Portal tokens live in process memory, so any session open
   before the restart is dead and needs a fresh login. Expected, worth knowing.
4. `business.driver` still has exactly **1** driver row (and it was empty after the C6/C7 cleanup),
   so the driver KPIs are verified only for `total=1, active=1`. Multi-driver behaviour is untested
   against live data.
5. **No Git baseline.** `Fleet-AI-Chatbot-NEW` has never been committed, so there is no diff or
   rollback commit for these five files — the hashes above are the only record.
6. **No reboot test in this phase.** The SYSTEM boot task and the port watchdog are what C7
   installed; I did not reboot to re-prove them.
7. Still owed from earlier phases: credential rotation (the app DB password also logs in as the
   `postgres` superuser over the WAN), and owner decisions D-1..D-21.

## Rollback

Restore the four edited files and delete `app/services/analytics_summary.py` +
`tests/test_c8_analytics_summary.py`, then `stop_backend_auto.bat` and relaunch. To undo only the
visible change, re-add the `demo-access-card` block to `static/index.html` — no cache version bump
is needed, `/` is served `no-store`.

## Secret hygiene for this report

Checked by value against all 30 `.env` entries before publishing. One collision was found and
fixed: the removed demo line's literal text is **identical to the real portal login value**, so an
early draft of this report leaked the ADMIN_UI login by quoting the string it was deleting. It is
now described instead of quoted. The remaining match is the business schema name, which is
configuration rather than a credential and already appears throughout the codebase; no password,
token, cookie or driver record is printed anywhere above. No log line containing an address was
displayed during verification.

