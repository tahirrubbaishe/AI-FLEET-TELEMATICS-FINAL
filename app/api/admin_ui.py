"""Admin portal routes (Phase C6): dev login plus the read/write endpoints the restored UI calls."""
from datetime import datetime
import math
from typing import Optional
from fastapi import APIRouter, Query, Depends
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import AsyncSession
import json
import logging
from urllib.parse import parse_qsl

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.admin_ui import authenticate, bind_device_to_current_user, get_scoped_device_ids, portal_name, portal_role, register_portal_user, require_portal_session
from app.core.config import settings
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
from app.schemas.job import JobCreate, JobResponse, JobStatusUpdate
from app.services import analytics_summary
from app.services import driver_analytics
from app.services import driver_jobs
from app.services import fleet_alerts
from app.services import jobs
from app.services import live_vehicles
from app.services import vehicle_intel
from app.services import vehicle_registry as registry

log = logging.getLogger(__name__)

login_router = APIRouter(tags=["admin-portal"])
data_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])

analytics_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])

fleet_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])

jobs_router = APIRouter(tags=["admin-portal"], dependencies=[Depends(require_portal_session)])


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
    token = await authenticate(email, password, traccar=getattr(request.app.state, "traccar", None))
    return PortalLoginResponse(access_token=token, name=portal_name(token), role=portal_role(token))


@login_router.post("/register", status_code=201, response_model=PortalLoginResponse)
async def portal_register(request: Request) -> PortalLoginResponse:
    try:
        payload = json.loads((await request.body()) or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Expected JSON registration payload")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    full_name = str(payload.get("name") or payload.get("full_name") or "")
    email = str(payload.get("email") or payload.get("username") or "")
    password = str(payload.get("password") or "")
    traccar = getattr(request.app.state, "traccar", None)
    token = await register_portal_user(
        full_name=full_name, email=email, password=password, traccar=traccar
    )
    return PortalLoginResponse(access_token=token, name=portal_name(token), role=portal_role(token))



@data_router.get("/drivers")
async def portal_drivers(
    db: AsyncSession = Depends(get_db),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    search: str | None = Query(default=None, max_length=200),
) -> dict:
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"items": [], "total": 0, "page": page, "page_size": page_size}
    res = await registry.list_drivers(
        db, page=page, page_size=page_size, search=(search or "").strip() or None
    )
    if sids is not None and isinstance(res, dict) and "items" in res:
        sid_set = set(sids)
        res["items"] = [d for d in res["items"] if d.get("traccar_device_id") in sid_set]
        res["total"] = len(res["items"])
    return res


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
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"items": []}
    res = await registry.list_available_vehicles(db, limit=limit)
    if sids is not None and isinstance(res, dict) and "items" in res:
        sid_set = set(sids)
        res["items"] = [v for v in res["items"] if v.get("device_id") in sid_set]
    return res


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
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"items": [], "total": 0, "unread": 0}
    try:
        res = await fleet_alerts.list_alerts(
            db, alert_type=alert_type, severity=severity, vehicle=vehicle, is_read=is_read,
            date_from=date_from or None, date_to=date_to or None, limit=limit, offset=offset,
        )
        if sids is not None and isinstance(res, dict) and "items" in res:
            sid_set = set(sids)
            res["items"] = [a for a in res["items"] if a.get("device_id") in sid_set or a.get("deviceid") in sid_set]
            res["total"] = len(res["items"])
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@fleet_router.get("/alerts/summary")
async def portal_alerts_summary(db: AsyncSession = Depends(get_db)) -> dict:
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"total": 0, "unread": 0, "critical": 0, "by_type": {}, "by_severity": {}, "top_vehicles": [], "trend": []}
    return await fleet_alerts.get_summary(db)


@fleet_router.get("/alerts/unread-count")
async def portal_alert_unread_count(db: AsyncSession = Depends(get_db)) -> dict:
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"unread": 0, "count": 0}
    unread = await fleet_alerts.unread_count(db)
    return {"unread": unread, "count": unread}


@fleet_router.post("/alerts/mark-read")
async def portal_alerts_mark_read(
    payload: PortalAlertsMarkReadRequest, db: AsyncSession = Depends(get_db)
) -> dict:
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
    if not await fleet_alerts.mark_event_read(db, event_id):
        raise HTTPException(status_code=404, detail="Alert not found")
    log.info("[ADMIN_UI] alert id=%s status=%s", event_id, status)
    return {"status": status, "alert_id": event_id, "marked_read": True}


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
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"items": [], "total": 0}
    res = await registry.list_vehicles(db, limit=limit)
    if sids is not None and isinstance(res, dict) and "items" in res:
        sid_set = set(sids)
        res["items"] = [v for v in res["items"] if v.get("traccar_device_id") in sid_set]
        res["total"] = len(res["items"])
    return res


@data_router.post("/vehicles", response_model=VehicleRegistryResponse, status_code=201)
async def portal_create_vehicle(
    request: Request, payload: VehicleRegistryRequest, db: AsyncSession = Depends(get_db)
) -> VehicleRegistryResponse:
    fields = payload.model_dump(exclude={"registration"})
    registration = payload.registration.strip()
    try:
        vehicle_id, created = await registry.upsert_vehicle(
            db, registration=registration, **fields
        )
    except LookupError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    await bind_device_to_current_user(db, getattr(payload, "traccar_device_id", None), getattr(request.app.state, "traccar", None))
    log.info("[ADMIN_UI] vehicle registration=%s id=%s created=%s", registration, vehicle_id, created)
    return VehicleRegistryResponse(vehicle_id=vehicle_id, registration=registration, created=created)


async def _assign(
    db: AsyncSession, *, driver_id: int, vehicle_id: int | None, device_id: int | None
) -> dict:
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


@jobs_router.get("/jobs")
async def portal_jobs(
    db: AsyncSession = Depends(get_db),
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"items": [], "total": 0}
    res = await driver_jobs.list_jobs(db, status=status, limit=limit)
    if sids is not None and isinstance(res, dict) and "items" in res:
        sid_set = set(sids)
        res["items"] = [j for j in res["items"] if j.get("traccar_device_id") in sid_set or j.get("device_id") in sid_set]
        res["total"] = len(res["items"])
    return res


@jobs_router.get("/jobs/stats")
async def portal_jobs_stats(db: AsyncSession = Depends(get_db)) -> dict:
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"total": 0, "counts": {}}
    return await driver_jobs.job_stats(db)


@jobs_router.post("/jobs/create", response_model=JobResponse, status_code=201)
async def portal_create_job(
    payload: JobCreate, db: AsyncSession = Depends(get_db)
) -> JobResponse:
    try:
        created = await jobs.create_job(db, payload)
    except jobs.JobCreateError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return JobResponse(**created)


@jobs_router.get("/jobs/{job_id}", response_model=JobResponse)
async def portal_job_detail(job_id: int, db: AsyncSession = Depends(get_db)) -> JobResponse:
    payload = await jobs.get_job(db, job_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobResponse(**payload)


@jobs_router.put("/jobs/{job_id}/status", response_model=JobResponse)
async def portal_job_status(
    job_id: int, payload: JobStatusUpdate, db: AsyncSession = Depends(get_db)
) -> JobResponse:
    updated = await jobs.update_job_status(
        db, job_id, status=payload.status, note=payload.note
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobResponse(**updated)


@jobs_router.delete("/jobs/{job_id}")
async def portal_job_delete(job_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    if not await jobs.delete_job(db, job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    log.info("[ADMIN_UI] job deleted id=%s", job_id)
    return {"status": "deleted", "job_id": job_id}


# =========================================================================
# NAYA ROUTE: TRIP REPLAY (Routes & Positions)
# =========================================================================
@data_router.get("/vehicles/positions")
async def get_vehicle_positions(
    deviceId: int,
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to")
):
    """
    Traccar se specific device ki route history (positions) fetch karta hai.
    Frontend isko /api/v1/vehicles/positions par call karta hai.
    """
    url = f"{settings.traccar_base_url}/api/reports/route"
    params = {"deviceId": deviceId, "from": from_date, "to": to_date}
    auth = (settings.pc12_api_user, settings.pc12_api_pass)

    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(url, params=params, auth=auth, timeout=30.0)
            
            if response.status_code != 200:
                log.error(f"Traccar Route API Error: {response.status_code} - {response.text}")
                raise HTTPException(
                    status_code=response.status_code, 
                    detail="Traccar se route fetch nahi ho saka."
                )
            
            positions = response.json()
            formatted_positions = [
                {
                    "latitude": p["latitude"],
                    "longitude": p["longitude"],
                    "fixTime": p["fixTime"],
                    "speed": p.get("speed", 0) 
                }
                for p in positions if "latitude" in p and "longitude" in p
            ]
            return formatted_positions
            
    except httpx.RequestError as e:
        log.error(f"Traccar Connection Error: {e}")
        raise HTTPException(status_code=503, detail="Traccar server se connect nahi ho pa raha.")
    except Exception as e:
        log.error(f"Route fetch error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# =========================================================================
# NAYA ROUTE: TRIPS HISTORY (Calculates historical trips)
# =========================================================================
def _calculate_distance(lat1, lon1, lat2, lon2):
    """Haversine formula to calculate distance in meters."""
    R = 6371000 
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

@data_router.get("/vehicles/trips")
async def get_vehicles_trips(
    from_: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    deviceId: Optional[int] = Query(None),
    db: AsyncSession = Depends(get_db)
):
    """
    Calculates historical trips based on GPS movements.
    """
    try:
        from_dt = datetime.fromisoformat(from_.replace('Z', '+00:00')).replace(tzinfo=None)
        to_dt = datetime.fromisoformat(to_date.replace('Z', '+00:00')).replace(tzinfo=None)
    except ValueError:
        return {"trips": [], "error": "Invalid date format"}

    # `p.address` is Traccar's own reverse-geocoded location; it is used by live_vehicles,
    # vehicle_intel and driver_analytics, so the column exists. We use it when present and fall
    # back to coordinates only for positions that have no address.
    query = """
        SELECT p.deviceid, p.latitude, p.longitude, p.speed, p.fixtime,
               coalesce(p.address, '') as address,
               d.name as device_name, 
               coalesce(nullif(btrim(v.registration), ''), d.name) as vehicle_name,
               dr.name as driver_name
        FROM public.tc_positions p
        JOIN public.tc_devices d ON d.id = p.deviceid
        LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = d.id
        LEFT JOIN business.driver dr ON dr.traccar_device_id = d.id
        WHERE p.fixtime >= :from_dt AND p.fixtime <= :to_dt
    """
    params = {"from_dt": from_dt, "to_dt": to_dt}
    
    if deviceId:
        query += " AND p.deviceid = :deviceId"
        params["deviceId"] = deviceId
        
    query += " ORDER BY p.deviceid, p.fixtime ASC"
    
    try:
        result = await db.execute(text(query), params)
        rows = result.mappings().all()
    except Exception as e:
        log.error(f"Error fetching positions for trips: {e}")
        return {"trips": []}

    trips = []
    current_trip = None
    last_pos = None

    def _location(row) -> str:
        addr = (row["address"] or "").strip()
        if addr:
            return addr
        return f"Lat: {row['latitude']:.4f}, Lon: {row['longitude']:.4f}"

    for row in rows:
        speed_kmh = (row["speed"] or 0) * 1.852
        is_moving = speed_kmh > 2.0

        if is_moving:
            if not current_trip:
                current_trip = {
                    "deviceId": row["deviceid"],
                    "deviceName": row["vehicle_name"] or row["device_name"],
                    "driverName": row["driver_name"] or "Unassigned",
                    "startTime": row["fixtime"].isoformat(),
                    "endTime": row["fixtime"].isoformat(),
                    "startAddress": _location(row),
                    "endAddress": _location(row),
                    "distance": 0.0
                }
            else:
                if last_pos:
                    dist = _calculate_distance(
                        last_pos["latitude"], last_pos["longitude"],
                        row["latitude"], row["longitude"]
                    )
                    current_trip["distance"] += dist
                current_trip["endTime"] = row["fixtime"].isoformat()
                current_trip["endAddress"] = _location(row)
                
            last_pos = row
        else:
            if current_trip and last_pos:
                time_diff = (row["fixtime"] - last_pos["fixtime"]).total_seconds()
                if time_diff > 300:
                    duration_ms = (last_pos["fixtime"] - datetime.fromisoformat(current_trip["startTime"])).total_seconds() * 1000
                    if current_trip["distance"] > 100:
                        current_trip["duration"] = duration_ms
                        trips.append(current_trip)
                    current_trip = None
                    last_pos = None

    if current_trip and last_pos:
        duration_ms = (last_pos["fixtime"] - datetime.fromisoformat(current_trip["startTime"])).total_seconds() * 1000
        if current_trip["distance"] > 100:
            current_trip["duration"] = duration_ms
            trips.append(current_trip)

    trips.reverse()
    return {"trips": trips}

# =========================================================================
# UPDATED ROUTE: UPDATE VEHICLE (PATCH) - Upsert Logic
# =========================================================================
@data_router.patch("/vehicles/{vehicle_id}")
async def portal_update_vehicle(
    vehicle_id: int, payload: VehicleRegistryRequest, db: AsyncSession = Depends(get_db)
) -> dict:
    from app.models.business_vehicle import VehicleRegistry
    
    result = await db.execute(
        select(VehicleRegistry).where(VehicleRegistry.traccar_device_id == vehicle_id)
    )
    vehicle = result.scalars().first()

    if not vehicle:
        result = await db.execute(
            select(VehicleRegistry).where(VehicleRegistry.registration == payload.registration)
        )
        vehicle = result.scalars().first()

    if not vehicle:
        vehicle = VehicleRegistry(
            registration=payload.registration.strip(),
            traccar_device_id=vehicle_id,
            vin=payload.vin,
            make=payload.make,
            model=payload.model,
            status="active"
        )
        db.add(vehicle)
        log.info("[ADMIN_UI] Created new vehicle from edit action device_id=%s", vehicle_id)
    else:
        payload_dict = payload.model_dump(exclude_unset=True)
        if "registration" in payload_dict:
            vehicle.registration = payload_dict["registration"].strip()
        
        if not vehicle.traccar_device_id and vehicle_id:
            vehicle.traccar_device_id = vehicle_id
            
        for field in ["vin", "make", "model", "year", "vehicle_type", "fuel_type", "status"]:
            if field in payload_dict and payload_dict[field] is not None:
                setattr(vehicle, field, payload_dict[field])
                
        log.info("[ADMIN_UI] Updated existing vehicle id=%s", vehicle.id)

    await db.commit()
    await db.refresh(vehicle)
    
    return {"status": "success", "vehicle_id": vehicle.id, "registration": vehicle.registration}


# =========================================================================
# NAYA ROUTE: VIN DECODE (NHTSA API)
# =========================================================================
@data_router.get("/vin/decode/{vin}")
async def decode_vin(vin: str):
    """NHTSA Government API se VIN decode karein (100% Free)"""
    url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}?format=json"
    
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(url, timeout=10.0)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail="VIN decoder service unavailable")
            
            data = resp.json()
            results = data.get("Results", [{}])[0]
            
            return {
                "make": results.get("Make") or "",
                "model": results.get("Model") or "",
                "year": results.get("ModelYear") or "",
                "engine": results.get("EngineModel") or results.get("DisplacementCC") or "",
                "fuel_type": results.get("FuelTypePrimary") or "",
                "manufacturer": results.get("Manufacturer") or "",
                "vehicle_type": results.get("VehicleType") or "",
                "body_class": results.get("BodyClass") or ""
            }
    except httpx.RequestError as e:
        log.error(f"VIN Decode Connection Error: {e}")
        raise HTTPException(status_code=503, detail="VIN decoder connection error")

@data_router.get("/vehicles/trips/eco")
async def get_vehicles_trips_eco(
    from_: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    deviceId: int = Query(...),
    db: AsyncSession = Depends(get_db),
):
    import json as _json
    try:
        from_dt = datetime.fromisoformat(from_.replace("Z", "+00:00")).replace(tzinfo=None)
        to_dt = datetime.fromisoformat(to_date.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return {"trips": [], "summary": {}}

    pos_rows = (await db.execute(text("""
        SELECT p.id, p.latitude, p.longitude, p.speed, p.fixtime,
               COALESCE(p.address, '') AS address,
               d.name AS device_name,
               COALESCE(NULLIF(BTRIM(v.registration), ''), d.name) AS vehicle_name,
               dr.name AS driver_name
        FROM public.tc_positions p
        JOIN public.tc_devices d ON d.id = p.deviceid
        LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = d.id
        LEFT JOIN business.driver dr ON dr.traccar_device_id = d.id
        WHERE p.deviceid = :did AND p.fixtime >= :fdt AND p.fixtime <= :tdt
        ORDER BY p.fixtime ASC LIMIT 12000
    """), {"did": deviceId, "fdt": from_dt, "tdt": to_dt})).mappings().all()

    ev_rows = (await db.execute(text("""
        SELECT e.id, e.type, e.eventtime, e.attributes,
               COALESCE(p.latitude, np.latitude) AS latitude,
               COALESCE(p.longitude, np.longitude) AS longitude,
               COALESCE(p.speed, np.speed, 0) AS speed
        FROM public.tc_events e
        LEFT JOIN public.tc_positions p ON p.id = e.positionid
        LEFT JOIN LATERAL (
            SELECT latitude, longitude, speed FROM public.tc_positions
            WHERE deviceid = e.deviceid AND fixtime BETWEEN e.eventtime - INTERVAL '2 minutes' AND e.eventtime + INTERVAL '2 minutes'
            ORDER BY ABS(EXTRACT(EPOCH FROM (fixtime - e.eventtime))) ASC LIMIT 1
        ) np ON p.latitude IS NULL
        WHERE e.deviceid = :did AND e.eventtime >= :fdt AND e.eventtime <= :tdt
        ORDER BY e.eventtime ASC LIMIT 2000
    """), {"did": deviceId, "fdt": from_dt, "tdt": to_dt})).mappings().all()

    parsed_evs = []
    for ev in ev_rows:
        raw = ev["attributes"]
        try:
            attrs = raw if isinstance(raw, dict) else (_json.loads(raw) if raw else {})
        except Exception:
            attrs = {}
        tag = f"{ev['type'] or ''} {attrs.get('alarm') or ''}".lower()
        etype = None
        if "overspeed" in tag:
            etype = "overspeed"
        elif "hardbraking" in tag or "braking" in tag:
            etype = "hard_braking"
        elif "hardacceleration" in tag or "acceleration" in tag:
            etype = "hard_accel"
        elif "hardcornering" in tag or "cornering" in tag:
            etype = "hard_cornering"
        if etype:
            parsed_evs.append({
                "time": ev["eventtime"],
                "type": etype,
                "label": etype.replace("_", " ").title(),
                "lat": ev["latitude"],
                "lon": ev["longitude"],
                "speedKmh": round(float(ev["speed"] or 0) * 1.852, 1),
            })

    def _loc(r):
        a = (r["address"] or "").strip()
        return a if a else f"{r['latitude']:.4f}, {r['longitude']:.4f}"

    trips = []
    cur = None
    last_p = None
    idle_sec = 0.0

    def _finalize(t, lp, idl_s):
        st_dt = datetime.fromisoformat(t["startTime"])
        en_dt = lp["fixtime"]
        total_min = max(1.0, (en_dt - st_dt).total_seconds() / 60.0)
        stop_min = round(idl_s / 60.0, 1)
        drive_min = round(max(1.0, total_min - stop_min), 1)
        dist_km = round(t["distanceMeters"] / 1000.0, 2)
        if dist_km < 0.15:
            return None
        avg_spd = round(dist_km / (drive_min / 60.0), 1) if drive_min > 0 else 0.0
        max_spd = round(t["maxSpeedKmh"], 1)
        t_evs = [e for e in parsed_evs if st_dt <= e["time"] <= en_dt]
        os_cnt = sum(1 for e in t_evs if e["type"] == "overspeed") + t["gpsOverspeed"]
        ha_cnt = sum(1 for e in t_evs if e["type"] == "hard_accel")
        hb_cnt = sum(1 for e in t_evs if e["type"] == "hard_braking")
        hc_cnt = sum(1 for e in t_evs if e["type"] == "hard_cornering")
        penalty = (os_cnt * 4.0) + (hb_cnt * 3.0) + (ha_cnt * 2.0) + (hc_cnt * 2.5) + (max(0.0, stop_min - 5.0) * 0.4)
        eco_score = max(0, min(100, int(round(100.0 - penalty))))
        grade = "A" if eco_score >= 90 else ("B" if eco_score >= 80 else ("C" if eco_score >= 70 else ("D" if eco_score >= 60 else "F")))
        base_l100 = 8.2 + (ha_cnt * 0.25) + (os_cnt * 0.35) + (stop_min * 0.05)
        est_fuel = round((dist_km * base_l100) / 100.0, 2)
        tip = "Smooth, fuel-efficient driving!" if eco_score >= 90 else (
            "Reduce overspeeding segments above 100 km/h to save fuel." if os_cnt > 0 else (
                "Avoid sudden throttle & braking bursts for a higher ECO grade." if (ha_cnt + hb_cnt) > 0 else "Reduce prolonged engine idling during stops."
            )
        )
        return {
            "id": len(trips) + 1,
            "deviceId": deviceId,
            "deviceName": t["deviceName"],
            "driverName": t["driverName"],
            "tripType": "Business",
            "startTime": t["startTime"],
            "endTime": en_dt.isoformat(),
            "startAddress": t["startAddress"],
            "endAddress": t["endAddress"],
            "distanceKm": dist_km,
            "driveMinutes": drive_min,
            "stopMinutes": stop_min,
            "avgSpeedKmh": avg_spd,
            "maxSpeedKmh": max_spd,
            "estFuelLiters": est_fuel,
            "consumptionL100km": round(base_l100, 1),
            "ecoScore": eco_score,
            "ecoGrade": grade,
            "overspeedCount": os_cnt,
            "hardAccelCount": ha_cnt,
            "hardBrakingCount": hb_cnt,
            "hardCorneringCount": hc_cnt,
            "coachingTip": tip,
            "events": [{**e, "time": e["time"].isoformat()} for e in t_evs],
            "startIdx": t["startIdx"],
            "endIdx": t["endIdx"],
        }

    for idx_p, row in enumerate(pos_rows):
        spd_kmh = float(row["speed"] or 0) * 1.852
        moving = spd_kmh > 2.5
        if moving:
            if not cur:
                cur = {
                    "deviceName": row["vehicle_name"] or row["device_name"],
                    "driverName": row["driver_name"] or "Unassigned",
                    "startTime": row["fixtime"].isoformat(),
                    "startAddress": _loc(row),
                    "endAddress": _loc(row),
                    "distanceMeters": 0.0,
                    "maxSpeedKmh": spd_kmh,
                    "gpsOverspeed": 1 if spd_kmh > 105.0 else 0,
                    "startIdx": idx_p,
                    "endIdx": idx_p,
                }
                idle_sec = 0.0
            else:
                if last_p:
                    cur["distanceMeters"] += _calculate_distance(last_p["latitude"], last_p["longitude"], row["latitude"], row["longitude"])
                if spd_kmh > cur["maxSpeedKmh"]:
                    cur["maxSpeedKmh"] = spd_kmh
                if spd_kmh > 100.0 and (not last_p or float(last_p["speed"] or 0) * 1.852 <= 100.0):
                    cur["gpsOverspeed"] += 1
                    parsed_evs.append({"time": row["fixtime"], "type": "overspeed", "label": "Overspeeding", "lat": row["latitude"], "lon": row["longitude"], "speedKmh": round(spd_kmh, 1)})
                cur["endAddress"] = _loc(row)
                cur["endIdx"] = idx_p
            last_p = row
        else:
            if cur and last_p:
                gap = (row["fixtime"] - last_p["fixtime"]).total_seconds()
                if gap > 300:
                    fin = _finalize(cur, last_p, idle_sec)
                    if fin:
                        trips.append(fin)
                    cur = None
                    last_p = None
                    idle_sec = 0.0
                else:
                    idle_sec += max(0.0, gap)
                    cur["endIdx"] = idx_p

    if cur and last_p:
        fin = _finalize(cur, last_p, idle_sec)
        if fin:
            trips.append(fin)

    trips.reverse()
    avg_eco = round(sum(t["ecoScore"] for t in trips) / len(trips), 1) if trips else 100.0
    return {
        "trips": trips,
        "summary": {
            "totalTrips": len(trips),
            "totalDistanceKm": round(sum(t["distanceKm"] for t in trips), 1),
            "avgEcoScore": avg_eco,
            "totalFuelLiters": round(sum(t["estFuelLiters"] for t in trips), 1),
        },
    }


_REV_GEO_CACHE = {}

@data_router.get("/geocode/reverse")
async def reverse_geocode_point(lat: float = Query(...), lon: float = Query(...)):
    key = f"{lat:.4f},{lon:.4f}"
    if key in _REV_GEO_CACHE:
        return {"address": _REV_GEO_CACHE[key]}
    try:
        async with httpx.AsyncClient(timeout=6.0, headers={"User-Agent": "A-Telematics-Fleet/1.0"}) as client:
            r = await client.get("https://openstreetmap.org", params={"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 16})
            if r.status_code == 200:
                d = r.json()
                a = d.get("address") or {}
                parts = [a.get("road") or a.get("suburb") or a.get("neighbourhood") or a.get("village") or a.get("town"), a.get("city") or a.get("county") or a.get("state")]
                clean = ", ".join([x for x in parts if x]) or d.get("display_name") or key
                _REV_GEO_CACHE[key] = clean
                return {"address": clean}
    except Exception:
        pass
    return {"address": key}

@data_router.post("/onboarding/first-vehicle", status_code=201)
async def portal_onboard_first_vehicle(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    try: payload = json.loads((await request.body()) or b"{}")
    except ValueError: raise HTTPException(status_code=400, detail="Invalid JSON")
    reg = str(payload.get("registration") or "").strip().upper()
    imei = str(payload.get("imei") or "").strip()
    proto = str(payload.get("protocol") or "teltonika").strip()
    if len(reg) < 2: raise HTTPException(status_code=400, detail="Enter a valid plate number")
    if not imei.isdigit() or not (8 <= len(imei) <= 20): raise HTTPException(status_code=400, detail="Enter numeric IMEI (8-20 digits)")
    traccar = getattr(request.app.state, "traccar", None)
    row = (await db.execute(text("SELECT id FROM public.tc_devices WHERE uniqueid = :u"), {"u": imei})).first()
    did = int(row[0]) if row else None
    if did is None and traccar is not None:
        try:
            d = await traccar.create_device(name=reg, unique_id=imei)
            if isinstance(d, dict) and d.get("id") is not None: did = int(d["id"])
        except Exception: pass
    if did is None:
        ins = (await db.execute(text("INSERT INTO public.tc_devices (name, uniqueid) VALUES (:n, :u) RETURNING id"), {"n": reg, "u": imei})).first()
        await db.commit(); did = int(ins[0])
    vid, created = await registry.upsert_vehicle(db, registration=reg, traccar_device_id=did, notes=f"Onboarding ({proto})")
    await bind_device_to_current_user(db, did, traccar)
    return {"status": "ok", "vehicle_id": vid, "traccar_device_id": did, "registration": reg, "imei": imei}
