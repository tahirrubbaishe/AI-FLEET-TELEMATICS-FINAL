# Phase C13 — alert read-state persistence, remaining alert routes, Git initialization

Run on 2026-10-28 against `Fleet-AI-Chatbot-NEW` (the new backend) and PC12 PostgreSQL. Alerts stayed
read-only against Traccar's `public.tc_events`; the only table this phase writes is the one it created,
in `business`, the schema this platform owns.

Status: **all four tasks shipped and live-verified.** 233 tests pass. One initial Git commit exists,
local only. Three findings need an owner decision, listed at the end; two of them are credential
exposures found while doing the pre-commit scan, and one of them is still live in served content.

---

## TASK 1 — `business.alert_read` and a read state that survives a restart

### The table

Created with exactly the DDL the brief specifies (and verified in `information_schema` afterwards):

```sql
CREATE TABLE business.alert_read (
    id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    alert_id BIGINT NOT NULL UNIQUE,
    read_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
```

Live shape, read back after the commit:

| check | result |
| --- | --- |
| `to_regclass('business.alert_read')` | `alert_read` — present, owned by `fleetai` |
| columns | `id bigint NOT NULL`, `alert_id bigint NOT NULL`, `read_at timestamptz NOT NULL default now()` |
| constraints | `alert_read_pkey` PRIMARY KEY (id), `alert_read_alert_id_key` UNIQUE (alert_id) |
| identity | `business.alert_read_id_seq` exists (`GENERATED ALWAYS AS IDENTITY`) |
| `business` table count | 25 → **26** |

`alert_id` deliberately has **no foreign key** into `public.tc_events`. Traccar owns that table and
prunes it; a referential edge from production storage into this schema would make Traccar's own
cleanup fail. The cost is that the table can outlive an event it points at, which is harmless for an
anti-join, and the service refuses to insert an id the stream does not hold (see below).

### The service change

The process-local `OrderedDict`, its cap, its high-water mark and `MAX_EVENT_ID_SQL` are **gone** —
nothing in the module answers "is this read?" without asking the table. The read state is now one join:

```sql
LEFT JOIN business.alert_read ar ON ar.alert_id = e.id
```

- `/alerts/unread-count` → `count(*) FILTER (WHERE ar.alert_id IS NULL)` over the 24 h bell window.
- `/alerts` → `ar.alert_id IS NOT NULL AS is_read` on every row, plus `?is_read=0/1` as the two
  anti-join arms. The join is only injected into the ordering pass when a request filters on it, so
  the default listing does not pay for an anti-join it does not use.
- `POST /alerts/mark-read` → `INSERT INTO business.alert_read (alert_id) SELECT unnest(CAST(:ids AS
  bigint[])) ON CONFLICT (alert_id) DO NOTHING RETURNING alert_id`. The response's count is the number
  of rows the table actually grew by, because `RETURNING` skips conflicts.
- `all: true` → the same insert as a `SELECT` of the window's unread ids, so a second click writes
  nothing. It marks the bell's 24 h window, not the whole stream — the C12 version stored Traccar's
  newest event id as a high-water mark, which silently marked future events read.
- Every id is checked against `tc_events` by primary key before it is inserted, so junk from a caller
  cannot grow the table that every bell poll anti-joins against.

One consequence worth stating plainly: `get_db` yields a session and never commits, so every write path
here calls `await db.commit()`. Without that the persistence the brief asked for would roll back on
every request. Both write paths do it, and a test asserts the commit count.

### Persistence proof

Two restarts, because "it is in a table" is not the same claim as "it survived a process that had never
seen those ids".

| step | evidence |
| --- | --- |
| before restart #1 | `business.alert_read` = 0 rows; `/alerts/unread-count` = 4710 |
| load C13 code | stopped supervisor 13024 / uvicorn 3848, started detached; health `{"status":"ok","database":"connected","traccar":"connected"}` on new PID 12856 |
| mark three real events | `669866` via `POST /alerts/mark-read`, `669865` via `PUT /alerts/669865/acknowledge`, `669858` via `DELETE /alerts/669858/dismiss` — all `200`, each `marked_read: true` |
| same process | `?is_read=1` returns exactly `[669858, 669865, 669866]`; the table holds exactly those 3 rows; unread 4706 |
| restart #2 | supervisor 6960 / uvicorn 12856 stopped, relaunched detached; health ok on **new PID 8580**, fresh portal token, empty process memory |
| after restart #2, `:3001` | `?is_read=1` still returns exactly `[669858, 669865, 669866]`; the newest five rows flag `[(669871, False), (669867, False), (669866, True), (669865, True), (669858, True)]` |
| after restart #2, `:8000` (Caddy) | the same three ids, the same five flags — one shared read state behind both ports |

Under the model this replaced, those three rows would have come back unread.

## TASK 2 — the remaining alert routes

### What was added

| route | shape | answers |
| --- | --- | --- |
| `POST /api/fleet/fdb/alerts/acknowledge` | the brief's `{alert_id}` body | `{"status": "acknowledged", "alert_id": …, "marked_read": true}` |
| `PUT /api/fleet/fdb/alerts/{event_id}/acknowledge` | the portal's call (`script.js:9480`) | identical |
| `POST /api/fleet/fdb/alerts/dismiss` | the brief's `{alert_id}` body | `{"status": "dismissed", …}` |
| `DELETE /api/fleet/fdb/alerts/{event_id}/dismiss` | the portal's call (`9500`, `9514`) | identical |
| `GET /api/fleet/fdb/alerts/summary` | `by_type` + `by_type_hours` added to the existing payload | `200` |

Eight alert routes are registered now, all behind `require_portal_session`:

```
GET /alerts · GET /alerts/summary · GET /alerts/unread-count · POST /alerts/mark-read
POST /alerts/acknowledge · PUT /alerts/{event_id}/acknowledge
POST /alerts/dismiss · DELETE /alerts/{event_id}/dismiss
```

The brief's paths and the client's paths are different, and only one of the two sets can end the 404s.
Both are served: the brief's body-based POSTs and the portal's `{id}`-in-path `PUT`/`DELETE` run the
same service call, so neither spelling is left broken and the contract in the brief is still met.

Live checks, all through Caddy on `:8000` and loopback on `:3001`:

```
[login] 200
[unread-count] 200 {'unread': 4710, 'count': 4710} 0.123s
[list]         200 rows=5 total=4710 unread=4710   0.259s
[mark-read]    200 {'status': 'ok', 'message': '1 alerts marked as read'}
[acknowledge PUT]  200 {'status': 'acknowledged', 'alert_id': 669865, 'marked_read': true}
[acknowledge POST] 200 {'status': 'acknowledged', 'alert_id': 669866, 'marked_read': true}
[dismiss DELETE]   200 {'status': 'dismissed', 'alert_id': 669858, 'marked_read': true}
[dismiss POST]     200 {'status': 'dismissed', 'alert_id': 669858, 'marked_read': true}
[acknowledge unknown id] 404 {'detail': 'Alert not found'}
[list is_read=1] 200 rows=[669858, 669865, 669866]  equal=True
[unread-count without a token] 401
```

Re-acknowledging an already-read id returned 200 and added no row (the table still held 3).

### What acknowledge and dismiss actually persist — and what they do not

They record **that the event was seen**, in `business.alert_read`, and nothing else. That is the whole
of their durable effect, because no acknowledgement storage exists on this platform and the brief did
not approve one. Consequences, stated rather than hidden:

- the list keeps answering `is_acknowledged: false`, `acknowledged_by: null`, `acknowledged_at: null`,
  `action_taken: null` — the same empty values the original backend returned on its Traccar fallback
  path (`data_import.py:2043`), and better than a status nobody stored;
- the summary card's `acknowledged` is a real `0`;
- an acknowledged or dismissed alert does leave the bell, because leaving the bell is the read flag;
- a `business.alert_ack`-shaped table (event id, actor, state, note, timestamp) is the honest fix for
  the two routes' names, and creating it is an **owner decision**, not this phase's to take.

`PUT /alerts/{id}/action`, `POST /alerts/create`, `GET|POST /alerts/preferences` and
`GET /alerts/severity-context` remain **not served**. Measured just now, all five probes return `404`
with a 22-byte JSON body. They are the portal's own dead ends, they are guarded the same way, and the
`severity-context` one is non-fatal because the client guards it with `if (contextRes.ok)`.

### The summary's by-type count

`GET /alerts/summary` now also returns the brief's "count of events by type over the last 24h" as
`by_type`, with the window named in `by_type_hours`. It is grouped in SQL by `(e.type, alarm-name)` —
so the regexp runs on the window's ~4.7k rows, not the table's 665k — and then classified by
`alert_type_for`, the same rule a page row follows. Live payload:

```
by_type_hours = 24
by_type = {"general": 1093, "device_moving": 930, "device_stopped": 921, "hard_acceleration": 780,
           "ignition_off": 317, "ignition_on": 316, "overspeed": 113, "gps_antenna_cut": 75,
           "accident": 42, "hard_cornering": 35, "jamming": 35, "power_off": 26, "sos": 10,
           "parking": 9, "drive": 5, "hard_braking": 2, "fatigue_driving": 1}
```

The parts sum to 4710, which is the same 24 h window `/alerts/unread-count` counted before any marks —
the two halves agree on the row set.

Two deliberate departures from the brief's example `{"overspeed": 10, "harsh_braking": 5}`:

- the key is `hard_braking`, the portal's own vocabulary (the dropdown, the label dictionary and the
  list filter all use it); `harsh_braking` is not a key anything in this system can filter on;
- the count is added beside C12's 30-day card keys rather than becoming the whole payload, because
  `behavior`, `behavior_trend`, `severity`, `top_vehicles` and `daily_trend` are what the four
  dashboard cards render. Replacing them with a flat by-type map would have broken a screen the C12
  phase had just fixed.

## TASK 3 — Git

```
repo      C:\Users\Administrator\Downloads\RAG BASED CHATBOT\Fleet-AI-Chatbot-NEW
commit    92788dc6e3594f48c688b032b03e9d21ec07cf9f  (short 92788dc)
message   Initial commit: Clean Fleet AI backend with analytics and alerts
branch    main (git init created it; no remote, no push, no history rewrite, git config untouched)
files     77 tracked · working tree clean afterwards
```

`.gitignore` keeps everything the brief asked for (`venv/`, `__pycache__/`, `.env`, `*.log`,
`node_modules/`) and adds three things the brief's list did not cover:

- `*.log.previous` and `backend_auto.pid` — the rotated supervisor logs are not matched by `*.log`,
  and the pid file is this machine's process number, not project content;
- `static/timeline-data.json` — see the finding below; it holds a live password, so it is kept out of
  history until the file itself is sanitized.

Verified after staging: `.env`, every `*.log`, `*.log.previous`, `backend_auto.pid` and
`static/timeline-data.json` are ignored (`git status --ignored`), and `git ls-files` matches none of
them. No remote is configured, so nothing was pushed and nothing can be by accident.

### The pre-commit scan, and what it found

Scan method, because the first attempt was worthless: matching every env value flags the words
`business`, `traccar`, `postgres`, `5432` and `3001` wherever they legitimately appear. The pass that
was kept sorts the deployment's values into **authenticators** (password/secret/token/api-key, and any
URL that embeds a credential), **login identities**, and **infrastructure** (hosts, ports, plain URLs),
then searches all 78 candidate files **by value** and reports only key names and counts. No value, no
matched line and no address-shaped token is ever printed.

Against the 77 staged files: **0 files contain an authenticator value.** Login identities were already
absent (`.env` is ignored, and the C11 sweep had purged the served statics); every address-shaped token
in the tests uses an `example`-class domain.

Two things the scan caught, both disclosed rather than absorbed:

1. **`static/timeline-data.json` contains the PC12 PostgreSQL password.** Entry 22 of 42, a 110-character
   `text` field, quotes a connection string that includes the same value `.env` holds for `DB_PASSWORD`
   and `PC12_DB_PASS`. The file **is served anonymously**: `GET /static/timeline-data.json` returns
   `200` and all 8619 bytes on both `:3001` and `:8000`. This is not something C13 introduced — C11's
   purge covered the three leak regions in `index.html`/`script.js` and did not reach this asset, and
   the file is already open as the C11 "stale statics" follow-up (the portal fetches it at
   `/timeline-data.json`, which the server does not mount, so the fetch 404s while the file stays
   readable one level in). I did **not** edit or delete it: it is served content and rotation/cleanup is
   an owner decision. It is excluded from the commit instead. **The password itself should be treated as
   disclosed** — it is the same value that also logs in as the `postgres` superuser over the WAN, the
   rotation item already open against this deployment.
2. **`phase_c6_report.md` quoted the portal login identity.** One occurrence of the `ADMIN_UI_EMAIL`
   value, at line 98. A report must not carry a credential, so that value is replaced in place with
   `[redacted in C13: portal login identity]`; the script confirms `occurrences replaced=1`,
   `value still present=0`. This is a correction to something I wrote in C6, and the only content change
   to a previous phase's artifact in this phase.

One smaller note in the same family, **left as-is and flagged**: `static/index.html` line 75 carries one
address-shaped token (16 characters) that matches no `.env` value — it came with the verbatim copy of
the original portal. It is in the commit, and it is already visible to anyone who loads the portal, so
committing it adds no new exposure. Redacting it is an owner call.

Also expected, not a finding: `git add` reported `LF will be replaced by CRLF` warnings for most text
files, which is this machine's existing `core.autocrlf`; per the standing rule I did not touch git
config.

## TASK 4 — restart and verification

Restarted twice through the approved pair (`cmd //c stop_backend_auto.bat`, then `start_backend_auto.bat`
created as a detached process via `Win32_Process.Create`), both times confirmed by listener PID change
and health JSON, never by a `200` on a launcher endpoint:

| after restart | processes | health |
| --- | --- | --- |
| #1 (loads C13) | launched PID 5972 (the `cmd /c start_backend_auto.bat` wrapper, which runs the supervisor) → uvicorn on 3001 = **12856** | `{"status":"ok","database":"connected","traccar":"connected"}` at the first 5 s poll |
| #2 (persistence proof) | stopped supervisor 6960 / uvicorn 12856; launched PID 8284 → uvicorn = **8580** | same, at the third 5 s poll (~15 s) |

The portal's in-memory token is gone after each restart, which is the C9 behaviour: a logged-in browser
tab gets a `401` and re-authenticates. Every verification above logged in programmatically from
settings, with no credential printed.

Latency, measured on the new process, against the C12 baseline:

| route | C12 | C13 (table-backed) | verdict |
| --- | --- | --- | --- |
| `/alerts/unread-count` | 0.11–0.21 s | 0.12–0.20 s | no regression from the anti-join |
| `/alerts?limit=50` | 0.24 s | 0.22–0.27 s | no regression |
| `/alerts?is_read=0&limit=50` | n/a | 0.27 s | the filter costs ~40 ms |
| `/alerts/summary` | 2.07–2.15 s | 2.17–2.32 s | +~0.15 s, exactly the by-type statement's measured cost |
| `/alerts/{unknown}/acknowledge` | n/a | 0.008 s → `404` | primary-key probe, no scan |

The `business` schema now holds 26 tables; `business.alert_read` holds 3 rows, all written by this
phase's verification. `public.*`, `ai_cms.*`, `planner.db`, Traccar, Caddy and PostgreSQL configuration
were not touched. Nothing was deleted, remapped or migrated. `ALLOW_UNVERIFIED_FALLBACK_WRITE` and
`AUTO_DRIVER_MAPPING_ENABLED` are untouched and still `False`.

## Tests

`233 passed` for the whole suite, run from the throwaway `c6_test_run` cwd with the repo on `PYTHONPATH`
(never `pytest .`, never the repo cwd — the app's SQLite paths are cwd-relative).

- `tests/test_c12_alerts.py` — 71 tests, rewritten to the table-backed model. It now asserts there is
  **no** in-memory read API left (`read_state`, `reset_read_state`, `is_marked`, `mark_event_ids`,
  `mark_through_event_id`, `READ_STATE_CAP` all absent), that the bell's `count(*) FILTER (WHERE
  ar.alert_id IS NULL)` and the row's `is_read` flag are the *same* join, that the two `INSERT`s target
  only `business.alert_read` with `ON CONFLICT (alert_id) DO NOTHING`, that a duplicate mark returns a
  count of 0, that junk ids are never inserted, that every write path commits exactly once, that reads
  never commit, and that no read statement contains `insert`/`update`/`delete`/`truncate`/`drop`/
  `alter`/`create`.
- `tests/test_c13_alert_actions.py` — 14 new tests: all eight routes registered with the right methods,
  the four unserved paths still absent (so a later phase cannot claim them silently), the action body
  contract, both ack/dismiss spellings marking read and committing, `404` on an id the stream does not
  hold, no action ever writing `public.*`, and `by_type_counts` merging `overspeed` +
  `deviceOverspeed` into one key while ordering by size.

The 14 failures the refactor produced in `test_c12_alerts.py` before it was rewritten were the point of
the change, not a regression: every one of them asserted the process-local behaviour the table replaced.

## Owed — owner decisions

1. **Rotate the PC12 database password** (`static/timeline-data.json` entry 22 leaks it to any
   anonymous visitor on `:3001` and `:8000`), then sanitize or delete that asset. Rotation was already
   owed for the `postgres` superuser share; this widens it.
2. **A `business.alert_ack`-shaped table** if `acknowledge` is to mean acknowledgement rather than
   "seen". Until then the two routes mark read, the list says `is_acknowledged: false`, and the card
   says `0` — all honest, none of it durable acknowledgement.
3. **The four unserved alert paths** (`/action`, `/create`, `/preferences`, `/severity-context`): serve
   them or delete the client's calls. They are the only alert 404s left.
4. Whether to **commit `phase_c13_report.md`** as a second commit — it was written after the initial
   one, so it is currently untracked, as are the scratch scripts outside the repo.
5. Standing items untouched by this phase: registry row `id=13` deletion, the logged-in browser pass,
   board-vs-panel idle score, `git push` (still no remote here, and the other repo's push remains
   blocked).

## Not verified

- **The browser.** Everything here is HTTP and SQL evidence. No logged-in portal session was driven
  through the bell, the Alerts page, the acknowledge/dismiss controls or the dashboard cards, so the
  UI's rendering of `by_type` and of a persisted `is_read` is unconfirmed. Statics did not change, so
  no `?v=` bump is required (still `?v=11.14`).
- **`mark-read` with `all: true` was not executed live.** It would insert the whole 24 h window
  (~4,700 rows) and empty the operator's real bell, which is a visible production effect beyond what
  verification needs. The `INSERT … SELECT` over that window is therefore unproven against the live
  server; what is proven is its `LEFT JOIN … ar.alert_id IS NULL` half, which is the same predicate the
  live `?is_read=0` list and the unread count ran over those rows in 0.12–0.27 s, plus the statement's
  behaviour in tests.
- **Multi-worker behaviour** is reasoned, not measured: the table is the single source, so it is shared
  by any number of workers, but only one uvicorn process runs here.
- **What happens when Traccar prunes a marked event** — the mark outlives the row and the anti-join
  never reaches it again. Believed harmless, not measured against a real prune.
