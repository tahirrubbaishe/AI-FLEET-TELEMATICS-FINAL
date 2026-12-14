"""Fleet-AI backend entrypoint (Phase C1 skeleton)."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.admin_ui import analytics_router as admin_ui_analytics_router
from app.api.admin_ui import data_router as admin_ui_data_router
from app.api.admin_ui import fleet_router as admin_ui_fleet_router
from app.api.admin_ui import jobs_router as admin_ui_jobs_router
from app.api.admin_ui import login_router as admin_ui_login_router
from app.api.auth import router as auth_router
from app.api.driver import router as driver_router
from app.core.config import settings
from app.db import SessionLocal, engine, test_connection
from app.services.delete_sync import run_delete_sync_loop
from app.services.traccar_client import TraccarClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("fleet_ai")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.traccar = TraccarClient(
        settings.traccar_base_url,
        settings.pc12_api_user,
        settings.pc12_api_pass,
        osmand_url=settings.osmand_url,
    )
    app.state.delete_sync = asyncio.create_task(
        run_delete_sync_loop(SessionLocal, app.state.traccar)
    )
    log.info("Backend starting (schema=%s)", settings.fleetai_schema)
    try:
        yield
    finally:
        app.state.delete_sync.cancel()
        with suppress(asyncio.CancelledError):
            await app.state.delete_sync
        await app.state.traccar.aclose()
        await engine.dispose()
        log.info("Backend stopped")


app = FastAPI(title="Fleet-AI Backend", version="0.1.0", lifespan=lifespan)

app.include_router(auth_router, prefix="/api/v1/auth")
app.include_router(driver_router, prefix="/api/v1/driver")
app.include_router(admin_router, prefix="/api/v1/admin")
app.include_router(admin_ui_login_router, prefix="/api/auth")
app.include_router(admin_ui_data_router, prefix="/api/v1")
# The portal's KPI summary lives outside the /api/v1 namespace because that is the path
# static/script.js requests; unknown paths under /api still return FastAPI's JSON 404.
app.include_router(admin_ui_analytics_router, prefix="/api")
# The alert bell polls the old backend's fleet namespace; the gate is the portal session's.
app.include_router(admin_ui_fleet_router, prefix="/api/fleet/fdb")
# Jobs tab: the UI asks the driver-admin namespace the old backend used, so it is mounted there.
app.include_router(admin_ui_jobs_router, prefix="/api/v1/driver/admin")

# Dev mode per the brief. allow_credentials stays False because a wildcard origin cannot
# be combined with cookies in any browser; set explicit origins before a client relies on them.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict[str, str]:
    database = "connected"
    try:
        await test_connection()
    except Exception as exc:  # probe must answer, not 500
        database = "error"
        log.warning("database probe failed: %s", type(exc).__name__)

    traccar = "connected"
    try:
        await app.state.traccar.get_server_info()
    except Exception as exc:
        traccar = "error"
        log.warning("traccar probe failed: %s", type(exc).__name__)

    status = "ok" if database == traccar == "connected" else "degraded"
    return {"status": status, "database": database, "traccar": traccar}


# The original admin portal: static/index.html and its assets are the old backend's files copied
# verbatim, so their own /static/... and /api/... request paths resolve here. Registered after the
# API routers on purpose; unknown paths still get FastAPI's JSON 404 rather than a catch-all 200
# that would make a dead endpoint look alive.
STATIC_DIR = Path(os.environ.get("FLEETAI_STATIC_DIR") or Path(__file__).resolve().parent.parent / "static")
# The React landing page (Fleet-AI-Landing-Page, `npm run build`) copied into static_landing/.
# Its index.html asks for ./assets/<hash>.js relative to the document, so the mount below is the
# only path those requests need.
LANDING_DIR = Path(os.environ.get("FLEETAI_LANDING_DIR") or Path(__file__).resolve().parent.parent / "static_landing")

NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache"}

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
if LANDING_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=LANDING_DIR / "assets"), name="landing-assets")


@app.get("/admin")
async def portal() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers=NO_CACHE)


if LANDING_DIR.is_dir():

    @app.get("/")
    async def landing() -> FileResponse:
        return FileResponse(LANDING_DIR / "index.html", headers=NO_CACHE)

else:

    @app.get("/")
    async def portal_root() -> FileResponse:
        """Fallback so a deployment without the landing build still serves the portal at /."""
        return FileResponse(STATIC_DIR / "index.html", headers=NO_CACHE)
