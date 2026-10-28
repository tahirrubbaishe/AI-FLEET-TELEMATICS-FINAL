# Phase C12 — C11 test-data cleanup, Alerts module activated

Date: 2026-10-28 (Asia/Karachi). Backend: `Fleet-AI-Chatbot-NEW` on `127.0.0.1:3001`, fronted by the
existing Caddy on `:8000`. Database: PC12 PostgreSQL (`business` owned here, `public.tc_*` read-only
Traccar storage). No Traccar, Caddy, PostgreSQL config, Git or credential change was made. No DDL was
run: `business` is still the 25 tables Phase B left. The only writes this phase performed are the two
approved `DELETE`s of TASK 1. `ALLOW_UNVERIFIED_FALLBACK_WRITE` and `AUTO_DRIVER_MAPPING_ENABLED` are
untouched, `planner.db` was not opened, and no sync was triggered.

## Files changed (final state on disk, and served)

| file | bytes | sha256 |
|---|---|---|
| `app/services/fleet_alerts.py` (new) | 29,847 | `fba86f88938ba281da922f441a57c938108ffe921d7d8b1a9a24fb87bba096e8` |
| `app/api/admin_ui.py` | 11,682 | `d6504052a4a78b50a0953932f8144143d6430abc7a94378a5495b30fcdb64148` |
| `app/schemas/admin_ui.py` | 703 | `0c6d99fea2114ef7f0bf6f8cb7848a57a4ef648bd051b0d0a9daffbc2f69b672` |
| `tests/test_c12_alerts.py` (new) | 16,397 | `4b5399f866ab624a2fc9e42049a11006379041bd08c9d9b5da59b5dce816c80f` |
| `tests/test_c10_vehicle_intel.py` | 13,091 | `e6bc2f9e7127cf19eefa507aee109513de854ac3bb48db660e64d4c9fdeac655` |

`static/` is unchanged, so `?v=` stays at **11.14** — a bump is only needed when a served static
changes, and the Alerts page and bell were already written against these endpoints.

---

## TASK 1 — the C11 test rows are deleted (with pre-flight and a backup)

Deleted from `business.vehicle_registry`, using the `fleetai` SQL role: **id 11** (registration
`TEST-123`) and **id 13** (the blank registration the C11 form bug created).

Pre-flight before any write:

- `business.driver_vehicle_assignment` — 0 open rows in the whole table (the live query uses
  `unassigned_at IS NULL`; the column is not `ended_at`), 0 referencing either id;
- `business.job` — 0 referencing rows; `business.maintenance_plan` — 0 referencing rows;
- all three foreign keys into `vehicle_registry` are `ON DELETE NO ACTION`, so a delete cannot cascade
  and a referencing row would have made the delete fail rather than orphan anything.

Both rows were copied out first to
`Documents\Qoder\2026-09-28\dcf5f8bd\c12_registry_rows_backup.json`
(sha256 `d87737be7294d1bf10a576d940d2d76ba1bf8d86d4b58c33cfe7a8ec26944e3b`) — that file contains the
registrations and driver-contact columns and is deliberately outside the repository; it is not printed
in this report.

After-state, re-queried: `business.vehicle_registry` count **2 → 0**, and 0 rows in
`driver_vehicle_assignment`, `job` and `maintenance_plan` referencing id 11 or 13. Nothing else was
touched. The cleanup script defaults to a dry run and refuses to delete while any child count is
non-zero.

---

## TASK 2 — the Alerts module is real, over `public.tc_events`

Four routes, all under the fleet prefix the UI was written against and all behind the existing
`require_portal_session` gate (the same router object, so none can be reached anonymously):

| method | path | what it answers |
|---|---|---|
| GET | `/api/fleet/fdb/alerts` | the bell modal (script.js:9325) and the Alerts page (10037) — one shape |
| GET | `/api/fleet/fdb/alerts/summary` | the dashboard cards (9671) |
| GET | `/api/fleet/fdb/alerts/unread-count` | the bell poll (9623) — the C10 constant-zero stub is gone |
| POST | `/api/fleet/fdb/alerts/mark-read` | one row opened (9458) and "Mark all read" (9469) |

Query parameters accepted are exactly the ones `loadAlertModalData()` / `loadAlertsPage()` build:
`alert_type`, `severity`, `vehicle`, `is_read`, `date_from`, `date_to`, `limit`, `offset`.

### Where the data comes from

`public.tc_events` (665,350 rows live) joined to `public.tc_devices` for the vehicle name. Traccar
here files driving quality as generic `type='alarm'` rows whose name lives in the `attributes` JSON
text, so an alert's type is that alarm value — or the event type when there is no alarm — lower-cased
with an underscore at each camel hump. `hardBraking` → `hard_braking`, `deviceMoving` →
`device_moving`. That is the same rule the portal's own filter dropdown is spelled with, so a filter
the operator picks is a filter the data can answer. The one exception is `deviceOverspeed`, which the
portal calls `overspeed`.

The rule is implemented twice, as twins that a test proves agree over every key in the vocabulary:
in Python for the rows a response carries, and in SQL for the filters and counts, where it is inverted
(`hard_braking` → `LIKE '%"alarm":"hardBraking"%'` / `e.type = ANY(...)`).

Severity follows the wording the portal prints on its own Severity Breakdown card: **critical** =
`accident, fatigue_driving, jamming, sos`; **warning** = the driving-quality, geofence and device keys
(`hard_braking … tow`, 17 of them); everything else is **info** — which is why `device_moving`,
`device_stopped`, `general`, `parking`, `trip` and `drive` are info rather than being quietly reassigned
or dropped.

### Why it is not the first draft

The first draft derived `alert_type` per row with `regexp_match` + `regexp_replace`, as `analytics_summary`
does. Measured against the live stream over the 60-day window the summary reads:

| classification strategy | 60-day aggregate | same counts? |
|---|---|---|
| per-row regexp | **7.64 s** | yes |
| `LIKE` on the exact quoted alarm name | **0.59 s** | yes |
| `strpos()` | 0.51 s | yes |

So the predicates replaced the regexp, and the list became two steps: the ordering pass carries only
`id` and `eventtime` and pages there, then `attributes` is re-read by primary key for that page.
Carrying a 4 KB JSON column through a sort of hundreds of thousands of rows was the other half of the
problem. End-to-end, before → after:

| call | before | after |
|---|---|---|
| `GET /alerts/summary` | 24.55 s | **2.07–2.15 s** |
| `GET /alerts` (default 24 h) | 0.34 s | **0.24 s** |
| `GET /alerts?date_from&date_to` (7 days) | 5.89 s | **0.64 s** |
| `GET /alerts` offset past the end (60-day floor) | 13.76 s | **1.31 s** |
| `GET /alerts/unread-count` | 0.19 s | **0.11–0.21 s** |

A date filter is clamped to a 60-day floor (`MAX_WINDOW_DAYS`) so one click on an old date cannot
become an unbounded scan of a shared production table; `limit` is capped at 500 (the client asks for
20 or 50) and a `vehicle` filter at 200 characters.

### Read state — process-local, on purpose, and stated plainly

The brief offered a 24-hour window *or* a local table "if needed". No table was created, because no
DDL was approved this phase. `mark-read` therefore keeps, in this process's memory, the event ids the
operator opened (insertion-ordered, capped at 5,000 so a 15-second poll cannot grow it) plus a
high-water event id left by "mark all read". That is safe here because uvicorn runs as one process with
one event loop (`backend_supervisor.ps1:86` starts it without `--workers`), so marks cannot diverge
between workers. **A restart clears them and the bell re-arms for the current window** — this happened
twice during this phase's own verification and is the expected behaviour, not a fault. If the owner
wants marks to survive a restart, that is a one-table DDL decision (`business.alert_read`) and is listed
under open items.

`unread` is the brief's own definition: events in `eventtime > now() - 24 hours` minus what this process
has shown. Because Traccar's event stream is dominated by routine movement and ignition events, the
bell shows the 99+ cap in a normal hour (~4,870 events). That is what "count events in the last 24
hours" produces on this fleet; a quieter definition (unread of `critical`+`warning` only) is one line of
code and is listed as an open item rather than assumed.

### JSON format returned by `GET /alerts`

Envelope: `{"alerts": [...], "total": <filtered count in the window>, "unread": <bell number>,
"limit": <echoed>, "offset": <echoed>}`. `total` comes from `count(*) OVER ()` on the page, so it is
the filtered total, not the page size; when the offset is past the end a separate `COUNT` runs, because
the window function vanishes with the rows it counted. `unread` is always the bell's 24-hour number,
never a count of this page.

One row, as returned live for a real harsh-braking event (vehicle name masked here, not in the API):

```json
{
  "id": 668013,
  "vehicle": "<vehicle name>",
  "alert_type": "hard_braking",
  "severity": "warning",
  "title": "Hard Braking",
  "message": "Traccar alarm / hardBraking recorded at 2026-10-28 00:38:26",
  "details": {"event_type": "alarm", "alarm": "hardBraking"},
  "is_read": false,
  "created_at": "2026-10-28T00:38:26+05:00",
  "is_acknowledged": false,
  "acknowledged_by": null,
  "acknowledged_at": null,
  "action_taken": null
}
```

Every key is one the portal reads at `renderAlertModalList()` / `renderAlertsPageTable()`.
`created_at` carries the `+05:00` offset because the panel passes it to `new Date(...)`, and a naive
stamp would render twelve hours out. `details` adds `geofence_id` on a geofence event.
`is_acknowledged` / `acknowledged_by` / `acknowledged_at` / `action_taken` are the empty values the
original backend's own Traccar fallback path returned — there is no acknowledgement storage on this
platform and the acknowledge/action/dismiss routes were not in this brief, so they are honest empties
rather than a fabricated state.

`GET /alerts/summary` returns `total`, `unread`, `acknowledged`, `behavior`, `behavior_trend`,
`severity`, `top_vehicles`, `daily_trend`, `window_days`, with the nested key sets the cards read
(`behavior_trend.*.{this_week,last_week,change_pct}`, `top_vehicles[].{vehicle,total,braking,accel,
cornering,speeding,idle}`, `daily_trend[].{date,count}`). `behavior.idle` and every
`top_vehicles[].idle` are a real **0** — this deployment files no idle events, and `deviceStopped`
means the vehicle stopped, not that it idled, so borrowing that count would print a number that does
not mean "Excessive Idle". `acknowledged` is a real 0 for the same reason. The two trend windows are
30 days against the 30 before, which is what the card's own "30d / Prev" labels print; the original
backend showed all-time figures beside those labels, and that disagreement is why the card looked
fabricated.

`top_vehicles` ranks on the driving-quality events and its `total` is the row's own parts
(braking + accel + cornering + speeding). The original ranked on every alert row a vehicle had, which
put the busiest vehicle first whether or not it drove badly. That is a deliberate change of meaning on
a card called "Top Repeat Offenders", and it is called out here rather than left silent.

`POST /alerts/mark-read` answers `{"status": "ok", "message": "<n> alerts marked as read"}` (or
`"All alerts marked as read"` / `"No alerts to mark"`). Ids are checked against `tc_events` first, so
junk ids cannot push real marks out of the capped state, and a call is capped at 1,000 ids (400 above
that).

---

## TASK 3 — restart and live verification

Restarted with the approved pair, `stop_backend_auto.bat` then `start_backend_auto.bat`
(supervisor first, then uvicorn — the C7 scripts, not `stage/`). The supervisor and its uvicorn child
came back under a detached process so the launcher tree outlives the tool session, and
`GET /api/health` returned `{"status":"ok","database":"connected","traccar":"connected"}`.

Verified against the running server, on `127.0.0.1:3001` and again through Caddy on `:8000`:

```
unread-count without a session: 401                       (the gate holds)
GET /alerts/unread-count: 200 keys=['count','unread'] unread=4874   (0.12s)
GET /alerts: 200 total=4874 unread=4874 rows=20                     (0.24s)
  page types={'device_stopped': 10, 'device_moving': 4, 'general': 6}
  first created_at=2026-10-28T12:19:22+05:00
  alert_type=hard_braking   -> 200 total=2   kinds=['hard_braking']
  alert_type=overspeed      -> 200 total=116 kinds=['overspeed']
  severity=critical         -> 200 total=86  kinds=['accident']
  severity=warning          -> 200 total=1080 kinds=['hard_acceleration']
  is_read=0                 -> 200 total=4874
  vehicle=ZZZZZZZ           -> 200 total=0
POST /alerts/mark-read {alert_ids:[id]} -> 200 '1 alerts marked as read'; unread 4874 -> 4873
  is_read=1 then returns total=1
POST /alerts/mark-read {all:true}       -> 200 'All alerts marked as read'; unread -> 0
bad date filter (date_from=28-10-2026)  -> 400 'date_from must be YYYY-MM-DD'
```

The brief asked for real harsh-braking or overspeed events from the last 24 hours: the 24-hour window
held **2 hardBraking** and **116 overspeed** events, and the 30-day summary card reports
`hard_braking 89, hard_acceleration 32,665, hard_cornering 3,128, overspeed 2,801, harsh_driving 38,683`
against `total 443,792` with severity `critical 4,413 / warning 126,111 / info 313,268`,
10 offender rows and 15 daily-trend points. None of those are placeholders.

The final restart of the phase was deliberate: the `all: true` call had zeroed the live bell, so the
backend was restarted once more to leave the read state empty. After it, `unread-count` returned 4,869
and the `overspeed` filter 115 — the window is live, and a logged-out request still gets 401.

Login was performed by a scratch script reading the values this backend already holds. No credential,
token, cookie, password, e-mail or event row value was printed into a log, this report, or any tool
argument; the verification output above is statuses, key names, counts and durations only.

---

## Tests

`tests/test_c12_alerts.py` (new) — **64 passed**. No database, no network, no secret. It pins: the
client's row and envelope key sets, the summary/behavior/top-vehicle key sets, the severity vocabulary
and the disjointness of its two lists, camel→snake ↔ snake→camel agreement for every key in the
vocabulary (including the `alarm` fallback bucket and both `overspeed` spellings), the filter clauses
binding their values rather than interpolating them, the read-state round-trip, cap eviction and
non-regressing high-water mark, the window floor and the rejected date shapes, all four routes
registered and gated behind `require_portal_session`, the list route's parameter names against the
client's query string, and that no statement in the module can write.

Full backend suite in the throwaway cwd (`dcf5f8bd\c6_test_run`, which stayed empty — no `planner.db`
opened): **212 passed**. One C10 test, `…answers_zero`, was updated rather than deleted: it asserted
the constant-zero stub this phase replaced, and now asserts the same 401 gate and the two spellings of
a real number.

Scratch probes used for measurement live in `Documents\Qoder\2026-09-28\dcf5f8bd\`
(`c12_preflight.py`, `c12_cleanup.py`, `c12_events_probe.py`, `c12_vocab_probe.py`,
`c12_speed_probe.py`, `c12_service_check.py`, `c12_route_check.py`, `c12_live_verify.py`). They are
outside the repository and none of them prints a secret or a data row.

---

## Disclosed, not fixed

1. **The bell reads 99+.** `unread` is the brief's 24-hour event count and this fleet produces ~4,870
   events an hour-window; ~2,200 of them per day are `deviceMoving`/`deviceStopped`. Say the word and
   the count becomes `critical`+`warning` only, or excludes routine movement — one line, and it changes
   what the number means, so it was not assumed.
2. **Read state dies with the process.** Marks survive polling and clicks, not restarts or crashes.
   Persistent marks need `business.alert_read` (a DDL decision this phase did not have).
3. **Acknowledgement is still empty.** `/alerts/{id}/acknowledge`, `/action`, `/dismiss`,
   `/alerts/create` and `/alerts/severity-context` remain unrouted — not in this brief, and they have
   no storage. The Alerts page tolerates `severity-context` failing (script.js:9676 checks `ok` before
   using it), so nothing breaks; the Acknowledged card and the ack columns are honest zeros/empties.
4. **Some UI filters have no source** and correctly return 0 rows. Over the last 60 days the stream
   contains 25 distinct `(event type, alarm name)` pairs; `speedAlert`, `deviceOffline`, `deviceOnline`,
   `powerCut`, `fault`, `removing`, `tow`, `excessiveIdle`, `idleAlert`, `maintenance`, `imeiMissing`
   and `customAlert` are not among them. Their dropdown entries are the portal's vocabulary, not data
   this server holds.
5. **The date floor is 60 days.** A `date_from` older than that is clamped, and the response reports
   the clamped window's total. Chosen because the table has no `eventtime` index — only
   `(deviceid, eventtime)` — and it is a shared production store.
6. **`vehicle=…` matches `tc_devices.name`**, which is how the portal's own vehicle column is filled.
   A registry registration that has no Traccar device cannot be found by that filter; `business`
   registration and Traccar device name are still two different worlds (C10/C11 open item).
7. **The pre-existing portal statics issues from C10/C11 are untouched** — the false "Fleet AI SQLite
   (PC13) — Connected" card, the FAQ "How do I sync data manually?" answer, the `timeline-data`
   host:port, and the leaderboard score semantics. Still open, still owner decisions.
8. **The running code is still not published.** Nothing was pushed; `origin` remains invisible to the
   stored credential and the working tree carries C3-C12.
9. **A stray background task** from earlier in this session (a pre-compaction "start the supervised
   backend" attempt) reported exit 127 — nothing was launched by it. Both restarts in this phase used
   the approved `stop_backend_auto.bat` / `start_backend_auto.bat` pair and were checked afterwards.
