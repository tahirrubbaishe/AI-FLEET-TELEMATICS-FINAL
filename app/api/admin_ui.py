"""Admin portal routes (Phase C6): dev login plus the read/write endpoints the restored UI calls.

Every data route hangs off `require_portal_session`, which accepts only the opaque tokens this
module hands out. The shapes below follow `static/script.js` (drivers table, assign modal), not
a hypothetical client, so the fields the UI reads are the fields returned.
"""

import json
import logging
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.admin_ui import authenticate, portal_name, require_portal_session
from app.db import get_db
from app.schemas.admin import VehicleRegistryRequest, VehicleRegistryResponse
from app.schemas.admin_ui import (
    PortalAlertActionRequest,
    PortalAlertsMarkReadRequest,
    PortalAssignAllRequest,
    PortalAssignRequest,
    PortalLoginResponse,
    PortalUnassignResponse,
)
from app.services import analytics_summary
from app.services import driver_analytics
from app.services import fleet_alerts
from app.services import live_vehicles
from app.services import vehicle_intel
from app.services import vehicle_registry as registry

log = logging.getLogger(__name__)

login_router = APIRouter(tags=["admin-portal"])
data_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])

# The restored UI asks for its KPI summary at /api/analytics/summary, outside the /api/v1 namespace
# the other data routes live in, so it needs its own router with the same session gate.
analytics_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])

# The alert bell polls /api/fleet/fdb/alerts/unread-count, a third namespace the UI was written
# against; same session gate, its own router because the prefix is not /api/v1.
fleet_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])


def _credentials_from_body(request: Request, raw: bytes) -> tuple[str, str]:
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type == "application/x-www-form-urlencoded":
        form = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
        return form.get("username") or form.get("email") or "", form.get("password") or ""

    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Expected JSON or form-encoded credentials")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    return (
        str(payload.get("email") or payload.get("username") or ""),
        str(payload.get("password") or ""),
    )


@login_router.post("/login", response_model=PortalLoginResponse)
async def portal_login(request: Request) -> PortalLoginResponse:
    email, password = _credentials_from_body(request, await request.body())
    token = authenticate(email, password)
    return PortalLoginResponse(access_token=token, name=portal_name())


@data_router.get("/drivers")
async def portal_drivers(
    db: AsyncSession = Depends(get_db),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    search: str | None = Query(default=None, max_length=200),
) -> dict:
    return await registry.list_drivers(
        db, page=page, page_size=page_size, search=(search or "").strip() or None
    )


# Declared before /drivers/{driver_id}/assign so the literal path wins over the int converter.
@data_router.post("/drivers/assign", status_code=201)
async def portal_assign(
    payload: PortalAssignAllRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _assign(
        db, driver_id=payload.driver_id, vehicle_id=payload.vehicle_id,
        device_id=payload.device_id,
    )


@data_router.get("/drivers/vehicles/available")
async def portal_available_vehicles(
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=5000, ge=1, le=20000),
) -> dict:
    """Phase C14: the picker lists Traccar's own fleet, not just what was mirrored locally.

    The default and ceiling follow `/vehicles/live` because the modal filters client-side over the
    whole array, so a paginated page here would hide most of the fleet behind a search box.
    """
    return await registry.list_available_vehicles(db, limit=limit)


@data_router.post("/drivers/{driver_id}/assign", status_code=201)
async def portal_assign_to_driver(
    driver_id: int, payload: PortalAssignRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _assign(
        db, driver_id=driver_id, vehicle_id=payload.vehicle_id, device_id=payload.device_id
    )


@data_router.post("/drivers/{driver_id}/unassign", response_model=PortalUnassignResponse)
async def portal_unassign(
    driver_id: int, db: AsyncSession = Depends(get_db)
) -> PortalUnassignResponse:
    if await registry.get_driver(db, driver_id) is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    closed = await registry.unassign_driver_vehicles(db, driver_id=driver_id)
    log.info("[ADMIN_UI] unassigned driver_id=%s closed=%s", driver_id, closed)
    return PortalUnassignResponse(driver_id=driver_id, closed_assignments=closed)


@data_router.get("/vehicles/live")
async def portal_live_vehicles(
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=5000, ge=1, le=20000),
) -> list[dict]:
    return await live_vehicles.list_live_vehicles(db, limit=limit)


@analytics_router.get("/analytics/summary")
async def portal_analytics_summary(db: AsyncSession = Depends(get_db)) -> dict:
    return await analytics_summary.get_summary(db)


# Phase C11: the Driver Intelligence tab. The literal paths are declared before
# /analytics/driver/{device_id} so that route's int converter cannot swallow `search`,
# `leaderboard` or `summary/stats` with a 422.
DriverWindow = Query(default=driver_analytics.DEFAULT_WINDOW_DAYS, ge=0,
                     le=driver_analytics.MAX_WINDOW_DAYS)


@analytics_router.get("/analytics/driver/search")
async def portal_driver_search(
    db: AsyncSession = Depends(get_db),
    q: str = Query(default="", max_length=200),
) -> list[dict]:
    return await driver_analytics.search_devices(db, q)


@analytics_router.get("/analytics/driver/summary/stats")
async def portal_driver_summary(
    db: AsyncSession = Depends(get_db), days: int = DriverWindow
) -> dict:
    return await driver_analytics.get_summary_stats(db, days=days)


@analytics_router.get("/analytics/driver/leaderboard")
async def portal_driver_leaderboard(
    db: AsyncSession = Depends(get_db), days: int = DriverWindow
) -> list[dict]:
    return await driver_analytics.get_leaderboard(db, days=days)


# The by-name path is the UI's fallback for a vehicle with no Traccar device id, which is exactly
# what a registry row added from the Add Vehicle form is.
@analytics_router.get("/analytics/driver/by-name/{vehicle_name}")
async def portal_driver_by_name(
    vehicle_name: str, db: AsyncSession = Depends(get_db), days: int = DriverWindow
) -> dict:
    return await driver_analytics.get_driver_detail_by_name(db, vehicle_name, days=days)


@analytics_router.get("/analytics/driver/{device_id}")
async def portal_driver_detail(
    device_id: int, db: AsyncSession = Depends(get_db), days: int = DriverWindow
) -> dict:
    return await driver_analytics.get_driver_detail(db, device_id, days=days)


@data_router.get("/vehicles/{device_id}/intel")
async def portal_vehicle_intel(
    device_id: int, db: AsyncSession = Depends(get_db)
) -> dict:
    payload = await vehicle_intel.get_intel(db, device_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    return payload


@fleet_router.get("/alerts")
async def portal_alerts(
    db: AsyncSession = Depends(get_db),
    alert_type: str = Query(default="", max_length=64),
    severity: str = Query(default="", max_length=16),
    vehicle: str = Query(default="", max_length=200),
    is_read: str = Query(default="", max_length=10),
    date_from: str | None = Query(default=None, max_length=10),
    date_to: str | None = Query(default=None, max_length=10),
    limit: int = Query(default=fleet_alerts.DEFAULT_LIMIT, ge=1, le=fleet_alerts.MAX_LIMIT),
    offset: int = Query(default=0, ge=0, le=1_000_000),
) -> dict:
    """The bell modal (script.js:9325) and the Alerts page (10037) share this one shape."""
    try:
        return await fleet_alerts.list_alerts(
            db, alert_type=alert_type, severity=severity, vehicle=vehicle, is_read=is_read,
            date_from=date_from or None, date_to=date_to or None, limit=limit, offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@fleet_router.get("/alerts/summary")
async def portal_alerts_summary(db: AsyncSession = Depends(get_db)) -> dict:
    """The dashboard cards above the Alerts table (script.js:9671).

    The cards read `behavior`, `behavior_trend`, `severity`, `unread`, `acknowledged`, `top_vehicles`
    and `daily_trend`, all 30-day figures, so those keys stay exactly as C12 shipped them. The C13
    brief's "count of events by type over the last 24h" is added beside them as `by_type` with its
    window named in `by_type_hours`, rather than replacing the payload the portal renders.
    """
    return await fleet_alerts.get_summary(db)


@fleet_router.get("/alerts/unread-count")
async def portal_alert_unread_count(db: AsyncSession = Depends(get_db)) -> dict:
    """The alert bell's poll (script.js:9623).

    `unread` is the key the bell reads and `count` is the spelling the rest of the fleet-alerts family
    uses; both are returned so the client cannot disagree with itself.
    """
    unread = await fleet_alerts.unread_count(db)
    return {"unread": unread, "count": unread}


@fleet_router.post("/alerts/mark-read")
async def portal_alerts_mark_read(
    payload: PortalAlertsMarkReadRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    """One row opened (9458) or the "Mark all read" button (9469)."""
    if payload.all:
        marked = await fleet_alerts.mark_all_read(db)
        log.info("[ADMIN_UI] alerts mark-all read newly marked=%s", marked)
        return {"status": "ok", "message": "All alerts marked as read"}

    ids = payload.alert_ids or []
    if not ids:
        return {"status": "ok", "message": "No alerts to mark"}
    if len(ids) > fleet_alerts.MAX_MARKED_IDS_PER_CALL:
        raise HTTPException(
            status_code=400,
            detail=f"At most {fleet_alerts.MAX_MARKED_IDS_PER_CALL} alert ids per call",
        )
    marked, unknown = await fleet_alerts.mark_read_event_ids(db, ids)
    log.info("[ADMIN_UI] alerts marked=%s unknown=%s", marked, unknown)
    return {"status": "ok", "message": f"{marked} alerts marked as read"}


async def _mark_alert_dealt(db: AsyncSession, event_id: int, status: str) -> dict:
    """Record that the operator dealt with one event, answered in the shape the brief specifies.

    `business.alert_read` holds only that an event was seen, so that is the whole of what acknowledge
    and dismiss can truthfully persist, and the alert does leave the bell because of it. Durable
    acknowledgement and dismissal states would need a table this phase did not approve, which is why
    the list still answers `is_acknowledged: false` rather than a status nobody stored.
    """
    if not await fleet_alerts.mark_event_read(db, event_id):
        raise HTTPException(status_code=404, detail="Alert not found")
    log.info("[ADMIN_UI] alert id=%s status=%s", event_id, status)
    return {"status": status, "alert_id": event_id, "marked_read": True}


# Two shapes for the same two actions. The brief names the body-based POSTs; the restored portal
# calls `PUT /alerts/{id}/acknowledge` (script.js:9480) and `DELETE /alerts/{id}/dismiss` (9500,
# 9514), and it is the client's 404 that has to stop, so both spellings are served.
@fleet_router.post("/alerts/acknowledge")
async def portal_alerts_acknowledge(
    payload: PortalAlertActionRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _mark_alert_dealt(db, payload.alert_id, "acknowledged")


@fleet_router.put("/alerts/{event_id}/acknowledge")
async def portal_alert_acknowledge(
    event_id: int, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _mark_alert_dealt(db, event_id, "acknowledged")


@fleet_router.post("/alerts/dismiss")
async def portal_alerts_dismiss(
    payload: PortalAlertActionRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _mark_alert_dealt(db, payload.alert_id, "dismissed")


@fleet_router.delete("/alerts/{event_id}/dismiss")
async def portal_alert_dismiss(
    event_id: int, db: AsyncSession = Depends(get_db)
) -> dict:
    return await _mark_alert_dealt(db, event_id, "dismissed")


@data_router.get("/vehicles")
async def portal_vehicles(
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=1000, ge=1, le=5000),
) -> dict:
    return await registry.list_vehicles(db, limit=limit)


@data_router.post("/vehicles", response_model=VehicleRegistryResponse, status_code=201)
async def portal_create_vehicle(
    payload: VehicleRegistryRequest, db: AsyncSession = Depends(get_db)
) -> VehicleRegistryResponse:
    fields = payload.model_dump(exclude={"registration"})
    registration = payload.registration.strip()
    try:
        vehicle_id, created = await registry.upsert_vehicle(
            db, registration=registration, **fields
        )
    except LookupError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    log.info("[ADMIN_UI] vehicle registration=%s id=%s created=%s", registration, vehicle_id, created)
    return VehicleRegistryResponse(vehicle_id=vehicle_id, registration=registration, created=created)


async def _assign(
    db: AsyncSession, *, driver_id: int, vehicle_id: int | None, device_id: int | None
) -> dict:
    """One assignment path for both keys the schema accepts.

    `device_id` is the Traccar row the picker showed, so it goes through the lazy mirror and the
    assignment is still stored against `business.vehicle_registry`; `vehicle_id` is already a local
    row. The schema guarantees exactly one is set, so a caller cannot pick a side of the two id
    spaces that overlap on this fleet.
    """
    try:
        if device_id is not None:
            result = await registry.assign_driver_vehicle_by_device(
                db, driver_id=driver_id, device_id=device_id, assigned_by=None
            )
        else:
            result = await registry.assign_driver_vehicle(
                db, driver_id=driver_id, vehicle_id=vehicle_id, assigned_by=None
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    log.info(
        "[ADMIN_UI] assigned assignment_id=%s driver_id=%s vehicle_id=%s device_id=%s "
        "mirrored=%s ended_previous=%s",
        result["assignment_id"], driver_id, result["vehicle_id"], device_id,
        result.get("mirrored"), result["ended_previous"],
    )
    return result
