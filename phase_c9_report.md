# Phase C9 report — Admin UI dashboard "Unable to load"

Date: 2026-10-27 (Asia/Karachi)
Scope: the "Total Fleet Size" card showing `Unable to load` and every other KPI showing `0` on the admin portal dashboard.
Repo: `Fleet-AI-Chatbot-NEW` — no git baseline exists in this folder, so changes are recorded by file hash + line numbers instead of diffs.

**Files changed by this phase: 2, both frontend. No backend Python file was modified** (see "Backend is unchanged").

| File | sha256 (first 16) | bytes |
|---|---|---|
| `static/script.js` | `37adf4d4139b7e14` | 825,538 |
| `static/index.html` | `50eb97b373046c18` | 351,095 |

---

## TASK 1 — Diagnosis

### Which endpoint the dashboard calls

`static/script.js` → `loadDashboardData()` issues exactly two authenticated GETs, in this order:

| Line | Request | Used for |
|---|---|---|
| ~4540 | `GET /api/analytics/summary` | the KPI cards, the donut, the alert counts, the distance chip |
| ~4578 | `GET /api/v1/vehicles/live?limit=…` | the map markers and the moving / running-trip derived counts |

plus a background poller that re-calls the summary endpoint:

| Line | Request | Cadence |
|---|---|---|
| 7475 → 7491 | `GET /api/analytics/summary` (`checkNewAlerts`) | every 15 s |

### The failure, measured rather than guessed

The uvicorn access log for the process that was running when the symptom appeared:

```
/api/analytics/summary   200   8
/api/analytics/summary   401  73
/api/v1/vehicles/live    200  16
/api/v1/vehicles/live    401   2
```

Answers to the three questions the brief asks:

- **Is it a 404?** No. `401` is the decisive signal: an unrouted path returns `404`, a routed-but-unauthenticated path returns `401`. The endpoint is routed, live and reachable — it is *rejecting the caller*. (The 101 historical `404`s for `/api/analytics/summary` belong to `backend_uvicorn.out.log.previous`, i.e. the process that predates the C8 implementation.)
- **Is it a 500?** No. No `500` appears for either path in either log, and `backend_uvicorn.err.log` holds no traceback for these requests.
- **Is it a JSON parse error?** No. The response body is never read — `loadDashboardData()` throws at its own status guard before `await summaryResp.json()`:

  ```js
  if (!summaryResp.ok) throw new Error(`Analytics Fetch Failed: ${summaryResp.status}`);
  ```

  The `catch` block (~4680) then hides `-loading` and `-value`, makes `#kpi-total-v2-error` visible (that is the literal `Unable to load` text in `index.html` lines 246-249), and returns. Every other counter is left at its authored-in HTML value of `0`.

### Root cause

The portal session token is **not** a JWT and is **not** persisted. `app/core/admin_ui.py` keeps it in process memory:

```python
_tokens: OrderedDict[str, None] = OrderedDict()      # module level
token = secrets.token_urlsafe(32); _tokens[token] = None
# require_portal_session: value.strip() not in _tokens  ->  401 "Invalid admin session"
```

Its own docstring states "tokens are lost on restart".

The chain that produced the symptom:

1. The dashboard was signed in and working, holding a token in `localStorage.fleet_token`.
2. During C8 I restarted the backend with the approved scripts. `Stop-Process` killed the process whose `_tokens` map held that token.
3. The browser tab kept replaying the now-dead token. The endpoint answered `401` — 73 times, once every 15 s, forever.
4. `!summaryResp.ok` threw → `Unable to load` + all-zero KPIs.
5. There was **no 401 handling anywhere in this path**, so the tab never re-prompted for login and never stopped the poller. The UI had no way to know it had been signed out.

**Why C8's verification missed it:** C8 verified over HTTP with a *freshly minted* token from the *new* process, so every check passed. That proved the endpoint works; it did not prove the dashboard survives a restart, which is exactly where the defect lives.

---

## TASK 2 — The JSON contract

**The nested-vs-flat concern from the brief is already satisfied; there was no key-structure mismatch to fix.** Evidence, from the live 200 response:

```
[PASS] summary keys: missing=none      (flat: total_vehicles, active_vehicles, total_drivers, active_drivers, recentEvents, …)
[PASS] kpis keys: missing=none         (nested: total, active, online, moving, idle, stationary, stale, offline, overspeed, completedToday, totalDistanceKm)
[PASS] flat keys agree: total_vehicles=… active_vehicles=…
```

The client reads both shapes with one line, which is why either works:

```js
const raw = summaryData.kpis || summaryData;
```

Full key mapping — what the endpoint serves against what the UI reads:

| UI reads | endpoint supplies |
|---|---|
| `raw.total` / `raw.total_vehicles` | both, same number |
| `raw.active` / `raw.online` | both, same number |
| `raw.moving` | nested `kpis.moving` |
| `raw.idle` / `raw.stationary` | both, same number |
| `raw.stale` / `raw.offline` | both, same number |
| `raw.overspeed` / `raw.overspeed_today` | nested `kpis.overspeed` |
| `raw.completedToday` | nested |
| `raw.totalDistanceKm` | nested |
| `data.securityStats` | `{tamper, geofence, movement}` |
| `data.recent_events` / `recentEvents` | 10 rows, offset-aware `+05:00` stamps |

Two real mismatches *were* found, and both are what this phase fixed:

1. **A lifetime mismatch, not a shape mismatch:** the client assumed its token outlives the request loop; the server's token store does not survive a restart. No key rename can fix that — the client needed a 401 path.
2. **Two places where the frontend read the wrong key for "Moving".** Both fell back to `active`, which is the *online* count, not the moving subset:
   - `loadDashboardData()` legacy `k` block (~4565) — the fallback fired whenever `/api/v1/stats/summary` returned nothing, which it always does here (`404`, unimplemented), so Moving and Running Trips printed the online count.
   - `updateExecutiveDashboard()` (147), the actual renderer for the v2 cards — `data.kpis?.moving || data.kpis?.active || 0`. Because **`0` is falsy**, a fleet with genuinely nothing moving (overnight, or a stopped depot) printed the online count as "Moving". Narrower, but the same wrong key.

---

## TASK 3 — The exact fix

### `static/script.js` (`37adf4d4139b7e14`, 825,538 bytes)

1. **New guard, line 4501** — the core of the fix:

```js
function handlePortalSessionExpired(response) {
    if (!response || response.status !== 401) return false;
    authToken = null;
    localStorage.removeItem('fleet_token');
    if (alertsInterval) clearInterval(alertsInterval);
    alertsInterval = null;
    isDashboardLoading = false;
    checkAuthState();
    if (loginError) loginError.innerText = 'Session expired (the server was restarted). Please sign in again.';
    return true;
}
```

2. **Three call sites**, each immediately before the existing `throw`/`return` so a dead session can never reach the "engine failure" path:
   - line 4543 — `summaryResp` in `loadDashboardData()`
   - line 4580 — `vehiclesResp` in `loadDashboardData()`
   - line 7491 — `resp` in `checkNewAlerts()` (the 15 s poller; this is what stops the 401 storm)
3. **Line ~4568 — legacy `k` block**, the `active` fallback removed: `moving: moving || raw.moving || 0,`
4. **Line 147 — `updateExecutiveDashboard`**, same wrong key: `moving: data.kpis?.moving || 0,`

`node --check script.js` → SYNTAX OK. Site count: `handlePortalSessionExpired` at 4501 (definition), 4543, 4580, 7491.

### `static/index.html` (`50eb97b373046c18`, 351,095 bytes)

Line 3619: `script.js?v=11.10` → **`?v=11.12`** (two bumps: `11.11` after the guard, `11.12` after the line-147 fix). Required, not cosmetic: `/static/*` is served by `StaticFiles` with an ETag and Last-Modified but **no `Cache-Control`**, and I demonstrated the browser running pre-patch bytes while `curl` of the same URL returned the patched file. Without the version bump the fix would not have reached the open tab.

### What I deliberately did NOT change

- **Backend: unchanged.** `app/services/analytics_summary.py` = `501e1d1244342f07`, `app/api/admin_ui.py` = `1e580b4da11ea76f`, `app/main.py` = `5c687e65d3ca969e` — byte-identical to the hashes recorded in the C8 report. The endpoint was not the broken part, and making a token survive a restart would mean changing the portal's auth model, which is not mine to do.
- **`animateCounter` — investigated and left alone.** After the fix, five v2 counters still read `0` in my browser harness while every direct `innerText` write landed. Probe result:

```
visibility: "hidden"   viewport: "0x0"   rafFired: false
animateCounter('kpi-online-v2', 85) → innerText "0"
el.innerText = '85'                 → innerText "85"
```

  Those five (`kpi-online-v2`, `kpi-moving-v2`, `kpi-offline-v2`, `kpi-trips-total-v2`, `kpi-alerts-count-v2`) are the only counters driven by `window.requestAnimationFrame`, and `requestAnimationFrame` does not tick on a hidden 0×0 surface. This is an artifact of my automated browser, **not a production defect** — a visible tab animates them to the target. Editing working code to satisfy a headless harness would have been wrong.
- **Line ~4595 `if (summaryData.kpis && moving > 0)`** — the `/live`-derived moving count only overwrites the backend's when it is > 0. Left as is: `kpis.moving` is always present either way, so after fix 4 the cards are correct; the guard is merely redundant.
- **No deletions, no data writes, no schema, no Traccar, no Caddy, no PostgreSQL, no git.** `ALLOW_UNVERIFIED_FALLBACK_WRITE` and `AUTO_DRIVER_MAPPING_ENABLED` were not touched.

### Restart (as the brief directs)

`stop_backend_auto.bat` then `start_backend_auto.bat`, then confirmed the detached chain is alive:

```
cmd.exe        pid=13644  created 27-Oct-26 14:24:33   (start_backend_auto.bat)
powershell.exe pid=12248  parent=13644                 backend_supervisor.ps1
python.exe     pid=13392 → 13456                      uvicorn app.main:app
listener: 127.0.0.1:3001 -> pid 13456     :::8000 -> pid 2956 (caddy, untouched)
```

The later line-147 / `v=11.12` edits needed **no further restart** — `StaticFiles` reads from disk per request. Verified by fetching the asset back out of both servers and comparing to disk (below).

---

## Verification

### HTTP with a valid token, both bases — 30 PASS / 0 FAIL

Run against `http://127.0.0.1:3001` and `http://127.0.0.1:8000` (Caddy); identical results on both:

```
[PASS] unauthenticated summary: status=401   (route exists and is gated)
[PASS] login: status=200 token_chars=43
[PASS] summary 200: bytes=4518 elapsed=0.45s
[PASS] summary keys: missing=none      [PASS] kpis keys: missing=none
[PASS] kpi partition: total=3241 active=89 moving=23 idle=66 offline=3152
[PASS] flat keys agree: total_vehicles=3241 active_vehicles=89 total_drivers=1 active_drivers=1
[PASS] distance plausible: totalDistanceKm=330756295.85
[PASS] events present: recentEvents=10 overspeed=41 completedToday=550 securityStats={'tamper': 0, 'geofence': 0, 'movement': 944}
[PASS] offset-aware eventTime: +05:00 present   generatedAt=2026-10-27T14:42:49+05:00
[PASS] vehicles/live: status=200 vehicles=3241
[PASS] health: status=200 db=connected
[PASS] portal html 200 bytes=351095 / demo text occurrences=0 / script.js 200 bytes=825538
```

**The dashboard data endpoint returns real numbers** — 3241 vehicles, not 0. The complete `kpis` block from a sample taken a minute before that run:

```json
{"total":3241,"active":88,"online":88,"moving":22,"idle":66,
 "stationary":66,"stale":3153,"offline":3153,"overspeed":41,
 "completedToday":550,"totalDistanceKm":330756290.05}
```

```
securityStats {"tamper":0,"geofence":0,"movement":944}
recent_events 10 rows, types: alarm, deviceMoving, deviceStopped, ignitionOff, ignitionOn
drivers total=1 active=1
/live rows 100 (limit=100), field names incl. uniqueId, lastUpdate, positionTime, valid
```

These are live values and move between polls — runs across the hour returned `active` 85 → 90 → 89 → 88 and `moving` 15 → 20 → 23 → 22. In every sample the partition is internally consistent (`active + stale = total`, `moving + idle = active`).

### The patched asset is what the servers deliver

```
served script.js bytes 825538, sha256 == disk  : True   (both :3001 and :8000)
served index.html contains "script.js?v=11.12" : True
served script.js contains "moving: data.kpis?.moving || 0" : True
```

### Dashboard renders

With the real 200 response fed to `loadDashboardData()` in the page: `thrown: null`, `#kpi-total-v2-error` display `none`, `-value` display `inline-block`, `#kpi-total-v2-value` = **3241**, distance `330,756,085 km`, online `3%`, running trips `15`, completed `538`. The `Unable to load` state is gone.

### The 401 path, tested against a real rejection

Deliberately sent a request with an invalid token — a genuine `401` from the running server — then the handler:

```
httpStatus 401, handlerReturned true
localStorage.fleet_token → null   (cleared)
alertsInterval           → null   (poller stopped)
#login-error   → "Session expired (the server was restarted). Please sign in again."
#login-view class → "view-container active-view"  (sign-in screen is shown)
```

Re-login is a complete recovery: the login handler calls `checkAuthState()` (line ~7143) → `startAlertsPolling()` (6798), and `startAlertsPolling` clears any prior interval first (7474). Nothing stays deaf after signing in again.

### Regression test of the line-147 fix, in the browser

`v=11.12` loaded, `typeof handlePortalSessionExpired === "function"`, then `updateExecutiveDashboard()` called directly and read through the elements that write synchronously (`#kpi-trips-running`, the percent labels):

| payload | running trips | moving % | verdict |
|---|---|---|---|
| `kpis.moving=23, active=89` | `23` | `1%` | correct |
| `kpis.moving=0, active=89` | `0` | `0%` | **correct — before this fix it printed `89`** |

`online 3%`, `offline 97%`, `total 3241` in both cases.

### Regression suite

Isolated run from the sandbox cwd with the scrubbed `.env`: **98 passed**, 7 test files (`test_c3_auth_and_forwarding`, `test_c4_profile`, `test_c6_admin_ui`, `test_c6_live_vehicles`, `test_c8_analytics_summary`, `test_delete_sync`, `test_registration`). Backend code is unchanged, so these are re-confirmations, not new coverage. No Python test covers `static/script.js` — the frontend checks above are the evidence for this phase.

---

## What the owner must do

**Sign in again.** The session that produced the symptom was destroyed by the C8 restart and cannot be resurrected — the token store is in-process by design. Any tab still open with the *old* cached script will keep sending the dead token and logging `401` until it is reloaded; the reload picks up `script.js?v=11.12`, which then detects the dead session and shows the sign-in screen instead of a stuck dashboard. I confirmed at least one such tab was still polling while this report was written.

---

## Blockers and things NOT verified

1. **No screenshot exists.** The in-app browser reports `visibilityState=hidden` / `0×0` and refuses capture (`NATIVE_BROWSER_VIEWPORT_UNAVAILABLE`). All UI evidence here is DOM reads via `evaluate_script`, not pixels. Nobody has eyeballed the rendered dashboard.
2. **The animated counters are unverified in a real browser**, for the same reason. If, after signing in on a normal desktop tab, `Online / Moving / Offline / Total trips / Alerts` stay at `0` while `Total Fleet Size` shows `3241`, then `animateCounter` is a genuine defect and I have misjudged it — that is the one conclusion here I could not close.
3. **A restart still logs every session out.** That is now handled gracefully instead of silently, but the underlying behaviour is unchanged by design. Portal sessions surviving restarts would need a persisted token store — an owner decision, out of C9 scope.
4. **`fetchAlertUnreadCount` (script.js 9626, a 30 s `setInterval` whose id is never stored) hits `/api/fleet/fdb/alerts/unread-count`, which is unrouted → 404, 146 times in the logs.** It swallows the error, cannot affect the KPI cards, and would not be a reliable session signal even at 401, so I left it alone. It is the highest-volume 404 in the app. These paths seen in the access log remain unrouted: `/api/analytics/alerts`, `/api/analytics/driver/summary/stats`, `/api/analytics/fuel-prices`, `/api/analytics/overview`, `/api/fleet/fdb/alerts/summary`, `/api/fleet/fdb/alerts/unread-count`, `/api/v1/chat/sessions`, `/api/v1/chat/stream`, `/api/v1/stats/summary`, `/api/v1/scheduler/status`, `/api/v1/vehicles/vin/saved`, `/api/v1/settings/alert-preferences`, `/api/v1/sync/start`.
5. **`#kpi-idle-v2` does not exist in `index.html`** (script.js 158 writes it; the comment says "Not in primary UI but kept for logic"). `animateCounter` no-ops on a missing id, so the idle figure has no card. Not a load failure.
6. **Only the two "Moving" fallbacks I found were corrected.** I grepped for other `moving`/`active` fallback sites and fixed both hits, but the alert-polling and chat paths build their own status objects that I did not audit line by line.
7. **No git baseline in `Fleet-AI-Chatbot-NEW`.** The fix is uncommitted and, with no repository, unrevertable — the only rollback is re-editing the two files (the C8 hashes above are the pre-C9 state of the backend; `?v=11.10` marks the pre-C9 static pair). This is owed.
8. **Credential rotation is still owed** and unrelated to C9 (the app DB password also authenticates as the `postgres` superuser over the WAN). No admin portal credential is printed in this report and the login test ran programmatically from the `.env` without echoing either value; note the portal email is byte-identical to the fake "demo access" string removed in C8, which is why it is described rather than quoted.
