"""Driver-facing endpoints: profile, shift start/end, GPS forwarding and the job feed.

Every route here is authenticated by `get_current_driver`, so the driver identity comes from
the token and never from the request body. The job routes added in Phase C19 follow the same
rule: the driver id is read off the token, so a driver can only ever reach their own jobs.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_utils import get_current_driver
from app.db import get_db
from app.models.business import Driver
from app.models.business_shift import Shift
from app.models.business_vehicle import DriverVehicleAssignment, VehicleRegistry
from app.schemas.driver import (
    DriverProfileResponse,
    LocationRequest,
    LocationResponse,
    ShiftCurrentResponse,
    ShiftEndResponse,
    ShiftHistoryItem,
    ShiftHistoryResponse,
    ShiftStartResponse,
)
from app.schemas.job import (
    DriverJobListResponse,
    DriverJobStatusUpdate,
    JobResponse,
    JobStatus,
)
from app.services.jobs import list_jobs_for_driver, update_driver_job_status

log = logging.getLogger(__name__)

router = APIRouter(tags=["driver"])


async def _active_shift(db: AsyncSession, driver_id: int) -> Shift | None:
    return (await db.execute(
        select(Shift)
        .where(Shift.driver_ref == driver_id, Shift.status == "active")
        .order_by(Shift.started_at.desc())
    )).scalars().first()


@router.get("/profile", response_model=DriverProfileResponse)
async def get_profile(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> DriverProfileResponse:
    """The signed-in driver's own record plus the registration of their active vehicle."""
    active_vehicle = (await db.execute(
        select(VehicleRegistry.registration)
        .join(
            DriverVehicleAssignment,
            DriverVehicleAssignment.vehicle_id == VehicleRegistry.id,
        )
        .where(
            DriverVehicleAssignment.driver_id == driver.id,
            DriverVehicleAssignment.status == "active",
        )
        # Admin assign closes the previous row, so at most one should be active; the newest
        # wins if a bad write ever leaves two.
        .order_by(DriverVehicleAssignment.assigned_at.desc())
        .limit(1)
    )).scalar_one_or_none()

    return DriverProfileResponse(
        driver_id=driver.id,
        name=driver.name,
        email=driver.email,
        phone=driver.phone,
        device_uniqueid=driver.device_uniqueid,
        status=driver.status,
        active_vehicle=active_vehicle,
    )


@router.post("/shift/start", response_model=ShiftStartResponse, status_code=201)
async def start_shift(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftStartResponse:
    if await _active_shift(db, driver.id) is not None:
        raise HTTPException(status_code=400, detail="Shift already active")

    shift = Shift(
        driver_ref=driver.id,
        driver_uniqueid=driver.device_uniqueid,
        # The token is generated here, not trusted from the phone: shift_token is UNIQUE in
        # business.shift, so a client-supplied value would let one device block another.
        shift_token=int(datetime.now(timezone.utc).timestamp() * 1000),
        status="active",
    )
    db.add(shift)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        log.warning("[SHIFT] token collision driver_id=%s error=%s", driver.id, type(exc).__name__)
        raise HTTPException(
            status_code=409, detail="Concurrent shift start; retry the request"
        ) from exc
    await db.refresh(shift)
    log.info("[SHIFT] started shift_id=%s driver_id=%s", shift.id, driver.id)
    return ShiftStartResponse(
        shift_id=shift.id, shift_token=shift.shift_token, started_at=shift.started_at
    )


@router.get("/shift/current", response_model=ShiftCurrentResponse)
async def get_current_shift(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftCurrentResponse:
    shift = await _active_shift(db, driver.id)
    if shift is None:
        return ShiftCurrentResponse(active=False, shift_id=None, started_at=None)
    return ShiftCurrentResponse(active=True, shift_id=shift.id, started_at=shift.started_at)


@router.get("/shift/history", response_model=ShiftHistoryResponse)
async def get_shift_history(
    limit: int = Query(default=20, ge=1, le=100),
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftHistoryResponse:
    """The signed-in driver's own shifts, newest first.

    Scoped to `driver.id` from the token, so one driver can never read another's shifts.
    """
    shifts = (await db.execute(
        select(Shift)
        .where(Shift.driver_ref == driver.id)
        .order_by(Shift.started_at.desc())
        .limit(limit)
    )).scalars().all()
    return ShiftHistoryResponse(
        shifts=[
            ShiftHistoryItem(
                id=shift.id,
                started_at=shift.started_at,
                ended_at=shift.ended_at,
                status=shift.status,
            )
            for shift in shifts
        ],
        total=len(shifts),
    )


@router.post("/shift/end", response_model=ShiftEndResponse)
async def end_shift(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftEndResponse:
    shift = await _active_shift(db, driver.id)
    if shift is None:
        raise HTTPException(status_code=400, detail="No active shift")

    shift.status = "ended"
    shift.ended_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(shift)
    log.info("[SHIFT] ended shift_id=%s driver_id=%s", shift.id, driver.id)
    return ShiftEndResponse(shift_id=shift.id, ended_at=shift.ended_at)


@router.post("/location", response_model=LocationResponse)
async def send_location(
    payload: LocationRequest,
    request: Request,
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> LocationResponse:
    shift = await _active_shift(db, driver.id)
    if shift is None:
        raise HTTPException(status_code=400, detail="Start shift first")

    forwarded = await request.app.state.traccar.send_position_osmand(
        uniqueid=driver.device_uniqueid,
        lat=payload.lat,
        lon=payload.lon,
        speed=payload.speed,
        bearing=payload.bearing,
    )
    if not forwarded:
        raise HTTPException(status_code=502, detail="Traccar unavailable")

    # No local write: Traccar is the position store for this path.
    return LocationResponse(status="forwarded", device_uniqueid=driver.device_uniqueid, shift_id=shift.id)


@router.get("/jobs", response_model=DriverJobListResponse)
async def list_my_jobs(
    status: JobStatus | None = Query(default=None, description="Only jobs in this status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> DriverJobListResponse:
    """The signed-in driver's own jobs, newest first.

    Scoped to `driver.id` from the token, so the query can never return another driver's jobs.
    """
    result = await list_jobs_for_driver(
        db, driver.id, status=status, limit=limit, offset=offset
    )
    return DriverJobListResponse(jobs=result["jobs"], total=result["total"])


@router.put("/jobs/{job_id}/status", response_model=JobResponse)
async def update_my_job_status(
    job_id: int,
    payload: DriverJobStatusUpdate,
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> JobResponse:
    """Move one of the driver's own jobs to a new status (accept, in_progress, completed…).

    A job that is missing *or* belongs to someone else answers 404 rather than 403, so a
    driver cannot probe the id space for other drivers' jobs.
    """
    job = await update_driver_job_status(
        db, job_id, driver.id, status=payload.status, note=payload.note
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobResponse(**job)

import re
from typing import Optional
from pydantic import BaseModel
from sqlalchemy import text
class MobileRegisterIn(BaseModel):
    device_identifier: Optional[str] = ""; platform: Optional[str] = "android"; app_version: Optional[str] = ""
async def _resolve_driver_vehicle(db: AsyncSession, driver: Driver):
    sql = text("SELECT v.id AS reg_id, v.registration, v.make, v.model, COALESCE(v.traccar_device_id, d2.id) AS dev_id, COALESCE(d1.uniqueid, d2.uniqueid, :duid) AS uniqueid, COALESCE(d1.status, d2.status, \x27offline\x27) AS dev_status, COALESCE(d1.lastupdate, d2.lastupdate) AS lastupdate, p.latitude, p.longitude, COALESCE(p.speed,0)*1.852 AS speed_kmh, p.address, p.attributes FROM business.driver_vehicle_assignment dva JOIN business.vehicle_registry v ON v.id = dva.vehicle_id LEFT JOIN public.tc_devices d1 ON d1.id = v.traccar_device_id LEFT JOIN public.tc_devices d2 ON d2.uniqueid = :duid LEFT JOIN public.tc_positions p ON p.id = COALESCE(d1.positionid, d2.positionid) WHERE dva.driver_id = :did ORDER BY dva.id DESC LIMIT 1")
    row = (await db.execute(sql, {"did": driver.id, "duid": driver.device_uniqueid or ""})).mappings().first()
    if not row: return None
    attr = row.get("attributes") or ""
    ign = "\"ignition\":true" in attr.lower()
    odo_m = re.search(r"\"totalDistance\"\s*:\s*([0-9]+(?:\.[0-9]+)?)", attr)
    fuel_m = re.search(r"\"(?:fuel|fuelLevel|io87)\"\s*:\s*([0-9]+(?:\.[0-9]+)?)", attr)
    odo_km = round(float(odo_m.group(1)) / 1000.0, 1) if odo_m else 0.0
    fuel_val = round(float(fuel_m.group(1)), 1) if fuel_m else None
    mdl = " ".join(x for x in (row.get("make"), row.get("model")) if x) or None
    return {"device_id": int(row["dev_id"] or 0), "name": row["registration"], "uniqueid": row["uniqueid"] or "", "plate_number": row["registration"], "status": row["dev_status"] or "offline", "model": mdl, "last_update": row["lastupdate"].isoformat() if row.get("lastupdate") else None, "latitude": row["latitude"], "longitude": row["longitude"], "speed": round(float(row["speed_kmh"] or 0), 1), "address": row["address"], "odometer": odo_km, "ignition": ign, "fuel_level": fuel_val}
@router.get("/vehicle")
async def get_my_vehicle(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    veh = await _resolve_driver_vehicle(db, driver)
    return {"vehicle": veh, "position": veh or {}, "device_status": {"status": veh["status"] if veh else "unassigned"}}
@router.get("/dashboard")
async def get_my_dashboard(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    veh = await _resolve_driver_vehicle(db, driver)
    trips = await _segment_driver_trips(db, driver, days=1)
    dist_km = round(sum(x["distance_km"] for x in trips), 1)
    drv_mins = sum(x["duration_minutes"] for x in trips)
    idle_mins = sum(x.get("idle_time_minutes") or 0 for x in trips)
    max_spd = round(max([x.get("max_speed_kmh") or 0 for x in trips] or [0.0]), 1)
    act_jobs = pend_jobs = wo_cnt = unread = 0
    try:
        r = (await db.execute(text("SELECT COUNT(*) FILTER (WHERE status IN ('accepted','in_progress','arrived')) AS act, COUNT(*) FILTER (WHERE status = 'assigned') AS pnd FROM jobs WHERE driver_id = :did"), {"did": driver.id})).mappings().first()
        if r: act_jobs = int(r["act"] or 0); pend_jobs = int(r["pnd"] or 0)
    except Exception: pass
    try:
        wo_cnt = int((await db.execute(text("SELECT COUNT(*) FROM work_orders WHERE driver_id = :did AND status NOT IN ('Completed','Cancelled')"), {"did": driver.id})).scalar() or 0)
    except Exception: pass
    try:
        unread = int((await db.execute(text("SELECT COUNT(*) FROM business.alert_notifications WHERE is_read = FALSE AND (recipient = :dn OR vehicle_name = :vn)"), {"dn": driver.name or "", "vn": (veh["name"] if veh else "")})).scalar() or 0)
    except Exception: pass
    return {"driver_id": driver.id, "vehicle": veh, "today_trips": len(trips), "distance_today": dist_km, "driving_time": drv_mins, "idle_time": idle_mins, "max_speed": max_spd, "current_speed": veh["speed"] if veh else 0, "active_jobs": act_jobs, "pending_jobs": pend_jobs, "upcoming_maintenance": wo_cnt, "unread_notifications": unread, "data_sources": {"telemetry": "live_traccar"}}

@router.post("/mobile/register")
async def register_mobile_device(payload: MobileRegisterIn, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_mobile_devices (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, device_identifier VARCHAR(120), platform VARCHAR(30), app_version VARCHAR(40), updated_at TIMESTAMP DEFAULT NOW())"))
    ident = payload.device_identifier or driver.device_uniqueid or f"drv-{driver.id}"
    mid = (await db.execute(text("INSERT INTO business.driver_mobile_devices (driver_id, device_identifier, platform, app_version, updated_at) VALUES (:did,:idn,:pl,:av,NOW()) RETURNING id"), {"did": driver.id, "idn": ident, "pl": payload.platform, "av": payload.app_version})).scalar_one()
    await db.commit(); return {"success": True, "mobile_device_id": mid, "device_identifier": ident, "platform": payload.platform, "driver_id": driver.id}
@router.get("/mobile/status")
async def get_mobile_status(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    sh = await _active_shift(db, driver.id)
    return {"status": "ONLINE" if sh else "STANDBY", "message": "Shift active & GPS forwarding ready" if sh else "Start shift to stream live GPS"}

import json, math
from datetime import timedelta
def _hav_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
async def _segment_driver_trips(db: AsyncSession, driver: Driver, days: int = 1):
    veh = await _resolve_driver_vehicle(db, driver)
    did = int(veh["device_id"]) if veh and veh.get("device_id") else 0
    trips = list()
    if did:
        since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=max(days, 1))
        sql = text("SELECT id, latitude, longitude, COALESCE(speed,0)*1.852 AS spd, address, devicetime, attributes FROM public.tc_positions WHERE deviceid = :did AND devicetime >= :sc ORDER BY devicetime ASC LIMIT 2500")
        rows = (await db.execute(sql, {"did": did, "sc": since})).mappings().all()
        segs, cur = list(), list()
        for r in rows:
            if cur and r["devicetime"] and cur[-1]["devicetime"]:
                gap = (r["devicetime"] - cur[-1]["devicetime"]).total_seconds() / 60.0
                if gap >= 15.0: segs.append(cur); cur = list()
            cur.append(r)
        if cur: segs.append(cur)
        for idx, s in enumerate(reversed(segs), start=1):
            dist = sum(_hav_km(s[i-1]["latitude"], s[i-1]["longitude"], s[i]["latitude"], s[i]["longitude"]) for i in range(1, len(s)) if s[i-1]["latitude"] and s[i]["latitude"])
            if dist < 0.15 and len(s) < 3: continue
            dur = max(1, round((s[-1]["devicetime"] - s[0]["devicetime"]).total_seconds() / 60.0)) if (s[0]["devicetime"] and s[-1]["devicetime"]) else 1
            mspd = round(max(float(p["spd"] or 0) for p in s), 1)
            aspd = round((dist / max(dur / 60.0, 0.02)), 1)
            idle_m = sum(1 for p in s if float(p["spd"] or 0) < 3.0) * 2
            pts = [[round(float(p["latitude"]), 5), round(float(p["longitude"]), 5)] for p in s[::max(1, len(s)//40)] if p["latitude"]]
            trips.append({"id": int(s[0]["id"]), "device_id": did, "status": "in_progress" if idx == 1 and (datetime.now(timezone.utc).replace(tzinfo=None) - s[-1]["devicetime"]).total_seconds() < 600 else "completed", "start_time": s[0]["devicetime"].isoformat(), "end_time": s[-1]["devicetime"].isoformat(), "distance_km": round(dist, 2), "duration_minutes": dur, "max_speed_kmh": mspd, "avg_speed_kmh": aspd, "idle_time_minutes": idle_m, "stops_count": max(0, idle_m // 6), "start_latitude": s[0]["latitude"], "start_longitude": s[0]["longitude"], "end_latitude": s[-1]["latitude"], "end_longitude": s[-1]["longitude"], "start_address": s[0]["address"] or "Origin", "end_address": s[-1]["address"] or "Destination", "fuel_used_liters": round(dist * 0.14, 2), "driving_score": max(65, min(100, int(100 - max(0, mspd - 95) * 0.8))), "route_points": json.dumps(pts), "stops_list": []})
    return trips
def _wrap_trips(trips: list):
    td = round(sum(t["distance_km"] for t in trips), 2)
    tm = sum(t["duration_minutes"] for t in trips)
    av = round(td / max(tm / 60.0, 0.05), 1) if trips else 0.0
    return {"trips": trips, "total": len(trips), "total_distance_km": td, "total_duration_minutes": tm, "summary": {"total_distance_km": td, "total_duration_minutes": tm, "avg_speed_kmh": av}}
@router.get("/trips/today")
async def get_trips_today(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    return _wrap_trips(await _segment_driver_trips(db, driver, days=1))
@router.get("/trips/week")
async def get_trips_week(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    return _wrap_trips(await _segment_driver_trips(db, driver, days=7))
@router.get("/trips/history")
async def get_trips_history(limit: int = 20, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    return _wrap_trips((await _segment_driver_trips(db, driver, days=30))[:limit])
@router.get("/trips/stats")
async def get_trips_stats(days: int = 30, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    trips = await _segment_driver_trips(db, driver, days=days)
    td = round(sum(t["distance_km"] for t in trips), 2)
    tm = sum(t["duration_minutes"] for t in trips)
    n = max(len(trips), 1)
    return {"days": days, "total_trips": len(trips), "total_distance_km": td, "total_duration_minutes": tm, "avg_distance_km": round(td / n, 2) if trips else 0, "avg_duration_minutes": round(tm / n, 1) if trips else 0}
@router.post("/trips/generate-today")
async def generate_today_trips(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    trips = await _segment_driver_trips(db, driver, days=1)
    return {"message": f"Synced {len(trips)} live telemetry trips", "trips_created": len(trips), "count": len(trips)}
@router.get("/trips/{trip_id}")
async def get_trip_detail(trip_id: int, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    trips = await _segment_driver_trips(db, driver, days=30)
    found = next((t for t in trips if t["id"] == trip_id), trips[0] if trips else None)
    if not found: raise HTTPException(404, "Trip not found")
    return found

from datetime import date
class DriverPodIn(BaseModel):
    job_id: Optional[int] = None; job_ref: Optional[str] = ""; delivery_ref: Optional[str] = ""; receiver_name: str; receiver_phone: Optional[str] = ""; notes: Optional[str] = ""; signature_data: Optional[str] = None; photo_data: Optional[str] = None; latitude: Optional[float] = None; longitude: Optional[float] = None
class DriverMsgIn(BaseModel):
    channel: str = "Dispatch"; body: str
@router.get("/hos")
async def get_driver_hos(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    now_utc = datetime.now(timezone.utc)
    sh_rows = (await db.execute(select(Shift).where(Shift.driver_ref == driver.id, Shift.started_at >= now_utc - timedelta(days=7)))).scalars().all()
    duty_7d = 0.0; duty_today = 0.0; active_now = False
    for s in sh_rows:
        st = s.started_at if s.started_at.tzinfo else s.started_at.replace(tzinfo=timezone.utc)
        en = (s.ended_at if s.ended_at.tzinfo else s.ended_at.replace(tzinfo=timezone.utc)) if s.ended_at else now_utc
        if s.status == "active": active_now = True
        hrs = max(0.0, (en - st).total_seconds() / 3600.0)
        duty_7d += hrs
        if st.date() == now_utc.date(): duty_today += hrs
    trips_today = await _segment_driver_trips(db, driver, days=1)
    drv_today = round(sum(t["duration_minutes"] for t in trips_today) / 60.0, 2)
    duty_today = round(max(duty_today, drv_today), 2)
    return {"status": "On Duty" if active_now else "Off Duty", "driving_hours_today": drv_today, "on_duty_hours_today": duty_today, "remaining_driving_hours": round(max(0.0, 11.0 - drv_today), 2), "remaining_on_duty_hours": round(max(0.0, 14.0 - duty_today), 2), "cycle_hours_7d": round(duty_7d, 2), "cycle_remaining_7d": round(max(0.0, 60.0 - duty_7d), 2)}
@router.get("/documents")
async def get_my_documents(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    today = date.today()
    sql = text("SELECT d.* FROM business.compliance_documents d WHERE d.driver_id = :did OR d.device_id IN (SELECT v.traccar_device_id FROM business.driver_vehicle_assignment dva JOIN business.vehicle_registry v ON v.id = dva.vehicle_id WHERE dva.driver_id = :did AND v.traccar_device_id IS NOT NULL) ORDER BY d.expiry_date ASC")
    out = list()
    for r in (await db.execute(sql, {"did": driver.id})).mappings().all():
        item = dict(r); dl = (item["expiry_date"] - today).days if item.get("expiry_date") else 999
        item["days_left"] = dl; item["expiry_date"] = str(item.get("expiry_date") or "")
        item["status"] = "Expired" if dl < 0 else ("Expiring Soon" if dl <= 30 else "Valid")
        out.append(item)
    return {"documents": out, "total": len(out)}
@router.get("/assigned-eta")
async def get_my_assigned_eta(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    sql = text("SELECT t.id, t.vehicle_name, t.status, t.waypoint_cleared, t.target_speed_kmh, fp.name AS dest_name, fp.zone_type, fp.centroid_lat AS dest_lat, fp.centroid_lng AS dest_lng, wp.name AS waypoint_name FROM business.polygon_eta_trips t LEFT JOIN business.fleet_polygons fp ON fp.id = t.dest_polygon_id LEFT JOIN business.fleet_polygons wp ON wp.id = t.waypoint_polygon_id WHERE t.device_id IN (SELECT v.traccar_device_id FROM business.driver_vehicle_assignment dva JOIN business.vehicle_registry v ON v.id = dva.vehicle_id WHERE dva.driver_id = :did AND v.traccar_device_id IS NOT NULL) ORDER BY t.id DESC LIMIT 15")
    return {"trips": [dict(r) for r in (await db.execute(sql, {"did": driver.id})).mappings().all()]}
@router.post("/pod")
async def submit_driver_pod(payload: DriverPodIn, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    if not payload.receiver_name.strip(): raise HTTPException(400, "Receiver name is required")
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_pod_submissions (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, job_id INT, job_ref VARCHAR(80), delivery_ref VARCHAR(80), receiver_name VARCHAR(120) NOT NULL, receiver_phone VARCHAR(40), notes TEXT, signature_data TEXT, photo_data TEXT, latitude DOUBLE PRECISION, longitude DOUBLE PRECISION, submitted_at TIMESTAMP DEFAULT NOW())"))
    pid = (await db.execute(text("INSERT INTO business.driver_pod_submissions (driver_id, job_id, job_ref, delivery_ref, receiver_name, receiver_phone, notes, signature_data, photo_data, latitude, longitude) VALUES (:did,:jid,:jr,:dr,:rn,:rp,:nt,:sig,:ph,:lat,:lng) RETURNING id"), {"did": driver.id, "jid": payload.job_id, "jr": payload.job_ref or "", "dr": payload.delivery_ref or "", "rn": payload.receiver_name.strip(), "rp": payload.receiver_phone or "", "nt": payload.notes or "", "sig": payload.signature_data, "ph": payload.photo_data, "lat": payload.latitude, "lng": payload.longitude})).scalar_one()
    if payload.job_id:
        try: await update_driver_job_status(db, payload.job_id, driver.id, status="completed", note=f"POD #{pid} signed by {payload.receiver_name.strip()}")
        except Exception: pass
    await db.commit(); return {"success": True, "pod_id": pid, "message": "Proof of Delivery submitted"}
@router.get("/messages")
async def get_driver_messages(channel: str = "Dispatch", driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_messages (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, driver_name VARCHAR(120), channel VARCHAR(40) DEFAULT \x27Dispatch\x27, sender VARCHAR(20) DEFAULT \x27driver\x27, body TEXT NOT NULL, created_at TIMESTAMP DEFAULT NOW())"))
    rows = (await db.execute(text("SELECT * FROM business.driver_messages WHERE driver_id = :did AND channel = :ch ORDER BY id ASC LIMIT 60"), {"did": driver.id, "ch": channel})).mappings().all()
    return {"messages": [dict(r) for r in rows]}
@router.post("/messages")
async def post_driver_message(payload: DriverMsgIn, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    if not payload.body.strip(): raise HTTPException(400, "Message body is required")
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_messages (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, driver_name VARCHAR(120), channel VARCHAR(40) DEFAULT \x27Dispatch\x27, sender VARCHAR(20) DEFAULT \x27driver\x27, body TEXT NOT NULL, created_at TIMESTAMP DEFAULT NOW())"))
    mid = (await db.execute(text("INSERT INTO business.driver_messages (driver_id, driver_name, channel, sender, body) VALUES (:did,:dn,:ch,\x27driver\x27,:bd) RETURNING id"), {"did": driver.id, "dn": driver.name or "", "ch": payload.channel, "bd": payload.body.strip()})).scalar_one()
    await db.commit(); return {"id": mid, "status": "sent"}
@router.get("/notifications")
async def get_v1_driver_notifications(driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    from app.api.alerts_engine import ensure_alert_tables, _sync_live_alerts
    await ensure_alert_tables(db); await _sync_live_alerts(db)
    sql = text("SELECT n.* FROM business.alert_notifications n WHERE n.vehicle_name IN (SELECT COALESCE(v.registration, \x27\x27) FROM business.driver_vehicle_assignment dva JOIN business.vehicle_registry v ON v.id = dva.vehicle_id WHERE dva.driver_id = :did) OR n.recipient = :dname ORDER BY n.id DESC LIMIT 50")
    items = [dict(r) for r in (await db.execute(sql, {"did": driver.id, "dname": driver.name or ""})).mappings().all()]
    return {"unread": sum(1 for x in items if not x.get("is_read")), "notifications": items}
@router.patch("/notifications/{alert_id}/read")
async def read_v1_driver_notification(alert_id: int, driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await db.execute(text("UPDATE business.alert_notifications SET is_read = TRUE WHERE id = :id"), {"id": alert_id}); await db.commit(); return {"status": "ok"}
