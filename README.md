# Fleet-AI Backend (NEW) — Phase C1 skeleton

A minimal FastAPI service that talks to PC12 PostgreSQL as the `fleetai` role and to the
PC12 Traccar REST API. It is a fresh skeleton next to the old backend; the old folder
(`..\\Fleet-AI-Chatbot`) is not imported, modified, or depended upon.

## Layout

```
Fleet-AI-Chatbot-NEW/
  app/
    __init__.py
    main.py                     FastAPI app, lifespan, CORS, GET /api/health
    core/
      __init__.py
      config.py                 pydantic-settings: PC12_* keys, schema, port
    db.py                       async engine + get_db() + test_connection()
    services/
      __init__.py
      traccar_client.py         session-cookie Traccar client (httpx)
  .env                          real values (gitignored, copied from the old folder)
  .env.example                  placeholders
  .gitignore
  requirements.txt
```

## Run

```
cd "C:\\Users\\Administrator\\Downloads\\RAG BASED CHATBOT\\Fleet-AI-Chatbot-NEW"
python -m venv venv
venv\\Scripts\\python.exe -m pip install -r requirements.txt
venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 3002
```

Then: `curl http://127.0.0.1:3002/api/health`

## Endpoints

| Route | Meaning |
|---|---|
| `GET /api/health` | `{"status","database","traccar"}` — `database` is `connected` only if `SELECT 1 FROM business.driver LIMIT 0` succeeds as `fleetai`; `traccar` is `connected` only if authenticated `GET /api/server` succeeds. `status` is `ok` when both connect, otherwise `degraded`. The endpoint always returns 200 with the probe outcomes; it does not raise. |

There is deliberately **no** catch-all route: the old backend's `@app.get("/{rest_of_path:path}")`
served HTML for any path, so a `200` on `/health` there proved nothing. Here an unknown path is a
real 404, and the only health signal is `/api/health`.

## Configuration notes

- **`PC12_DB_PORT` means different things in the two folders.** The old `.env` uses it for MySQL on
  3306. This app connects to PostgreSQL, so the local `.env` sets it to **5432**, and `config.py`
  defaults to 5432 if the key is absent. Do not copy the old value across.
- `search_path` is set per-connection to `business, public`. `business` is owned by `fleetai`;
  `public` holds the Traccar-owned `tc_*` tables, which `fleetai` may only read.
- SSL is explicitly off (`ssl=False`): the PC12 server refuses an SSL upgrade, and this matches the
  verified Phase A/B connection path. Traffic, including credentials, is cleartext on that WAN link.
- The DSN is built with `sqlalchemy.engine.URL.create`, so a password containing special characters
  is percent-encoded rather than breaking the URL.

## Traccar client

`app/services/traccar_client.py` authenticates with `POST /api/session` and keeps the `JSESSIONID`
cookie in the `httpx.AsyncClient` jar. A `401` triggers exactly one re-authentication and retry; a
second `401` raises rather than being retried around. Timeout is 15 s.

Read-only: `get_server_info()`, `get_positions()`.
Mutating (implemented, **not** called by anything yet): `create_user()`, `create_device()`,
`link_permission()`, `delete_user()`, `delete_device()`. Traccar's JSON field for an IMEI is
`uniqueId`, so `create_device` sends that rather than `uniqueid`.

## Status / limits of this skeleton

- No auth on the app itself: `/api/health` is unauthenticated by design because it reports only
  connectivity, never data. Do not add data-returning routes without a dependency on `get_current_user`.
- No Alembic setup yet (`alembic` is installed but there is no `alembic.ini` or migration env).
- No tests, no scheduler, no ORM models, no driver/alert API.
