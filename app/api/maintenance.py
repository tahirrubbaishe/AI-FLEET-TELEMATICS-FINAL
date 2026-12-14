from fastapi import APIRouter, Depends, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text
from app.db import get_db
from app.models.business_vehicle import VehicleRegistry
from app.services import live_vehicles
from app.services.dvir import DvirError, MAX_IMAGE_PAYLOAD_CHARS, create_dvir
from app.core.auth_utils import get_current_driver
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.models.business import Driver
from datetime import datetime
from pydantic import BaseModel
from typing import Optional, List, Union

router = APIRouter(prefix="/api/maintenance", tags=["Maintenance"])

# ==========================================
# HELPER: PARSE JOB ID (Accepts "WO-1" or "1")
# ==========================================
def parse_job_id(job_id: Union[str, int]) -> int:
    """Backend accepts both 'WO-1042' or '1042' formats."""
    if isinstance(job_id, str):
        return int(job_id.replace("WO-", "").replace("wo-", "").strip())
    return int(job_id)

# ==========================================
# HELPER: CREATE/UPDATE TABLES
# ==========================================
import asyncio
import time

_tables_ready = False
_tables_lock = asyncio.Lock()


async def ensure_workshop_tables(db: AsyncSession):
    """Create/alter the tables ONCE per server run.

    The admin portal fires several requests in parallel; running the DDL in each of them made
    them collide on first use (HTTP 500). A process lock plus a Postgres advisory lock fixes it.
    """
    global _tables_ready
    if _tables_ready:
        return
    async with _tables_lock:
        if _tables_ready:
            return
        await _ensure_workshop_tables_impl(db)
        _tables_ready = True


async def _ensure_workshop_tables_impl(db: AsyncSession):
    await db.execute(text("SELECT pg_advisory_xact_lock(724001)"))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS work_orders (
            id SERIAL PRIMARY KEY,
            vehicle_id INTEGER,
            driver_id INTEGER,
            workshop_name VARCHAR,
            type VARCHAR,
            status VARCHAR,
            priority VARCHAR,
            total_cost FLOAT DEFAULT 0.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS inspections (
            id SERIAL PRIMARY KEY,
            work_order_id INTEGER,
            type VARCHAR,
            odometer FLOAT,
            issues TEXT,
            pass_status BOOLEAN,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    # DVIR: the driver app's walk-around inspection (Phase C20). Its signature is a base64 data
    # URL and the odometer photo may be a URL, so both are TEXT rather than VARCHAR.
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS dvirs (
            id SERIAL PRIMARY KEY,
            driver_id INTEGER,
            vehicle_id INTEGER,
            vehicle_registration VARCHAR,
            type VARCHAR,
            odometer FLOAT,
            odometer_photo TEXT,
            checklist JSONB,
            signature_url TEXT,
            result VARCHAR,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    # Every status change of a work order (who, when, why). Feeds the Kanban "time in status".
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS status_history (
            id SERIAL PRIMARY KEY,
            work_order_id INTEGER,
            from_status VARCHAR,
            to_status VARCHAR,
            changed_by VARCHAR,
            reason TEXT,
            changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    # Workshops: real garages with GPS coordinates (used for nearest-workshop suggestion).
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS workshops (
            id SERIAL PRIMARY KEY,
            name VARCHAR NOT NULL,
            address TEXT,
            phone VARCHAR,
            latitude DOUBLE PRECISION,
            longitude DOUBLE PRECISION,
            specialties TEXT,
            capacity INTEGER DEFAULT 5,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    # Parts inventory: stock list, every stock change, and the parts used on each work order.
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS parts_inventory (
            id SERIAL PRIMARY KEY,
            name VARCHAR NOT NULL,
            part_number VARCHAR,
            category VARCHAR,
            unit VARCHAR DEFAULT 'pcs',
            quantity DOUBLE PRECISION DEFAULT 0,
            min_level DOUBLE PRECISION DEFAULT 0,
            unit_price DOUBLE PRECISION DEFAULT 0,
            supplier VARCHAR,
            location VARCHAR,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS stock_movements (
            id SERIAL PRIMARY KEY,
            part_id INTEGER,
            movement_type VARCHAR,
            quantity DOUBLE PRECISION,
            balance_after DOUBLE PRECISION,
            unit_price DOUBLE PRECISION,
            work_order_id INTEGER,
            note TEXT,
            changed_by VARCHAR,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS work_order_parts (
            id SERIAL PRIMARY KEY,
            work_order_id INTEGER,
            part_id INTEGER,
            part_name VARCHAR,
            part_number VARCHAR,
            quantity DOUBLE PRECISION,
            unit_price DOUBLE PRECISION,
            line_total DOUBLE PRECISION,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_parts_part_number ON parts_inventory (LOWER(part_number)) "
        "WHERE part_number IS NOT NULL AND part_number <> ''"
    ))
    await db.execute(text("CREATE INDEX IF NOT EXISTS ix_stock_movements_part ON stock_movements (part_id)"))
    await db.execute(text("CREATE INDEX IF NOT EXISTS ix_work_order_parts_wo ON work_order_parts (work_order_id)"))
    # Add new columns safely (PostgreSQL 9.6+)
    try:
        await db.execute(text("ALTER TABLE inspections ADD COLUMN IF NOT EXISTS checklist JSONB;"))
        await db.execute(text("ALTER TABLE inspections ADD COLUMN IF NOT EXISTS photos JSONB;"))
        await db.execute(text("ALTER TABLE inspections ADD COLUMN IF NOT EXISTS signature_url VARCHAR;"))
    except Exception as e:
        print(f"Column alter warning (safe to ignore if already exists): {e}")
    # work_orders gains the fields a defect job needs; rows created before this phase keep NULL.
    try:
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS title VARCHAR;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS description TEXT;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS dvir_id INTEGER;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS workshop_id INTEGER;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS labour_cost FLOAT DEFAULT 0;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS parts_cost FLOAT DEFAULT 0;"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS work_notes TEXT;"))
        await db.execute(text("ALTER TABLE workshops ADD COLUMN IF NOT EXISTS source VARCHAR DEFAULT 'manual';"))
        await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS reject_reason TEXT;"))
    except Exception as e:
        print(f"Column alter warning (safe to ignore if already exists): {e}")
    await db.commit()

# ==========================================
# MAINTENANCE DASHBOARD
# ==========================================
@router.get("/dashboard", dependencies=[Depends(require_portal_session)])
async def get_maintenance_dashboard(request: Request, db: AsyncSession = Depends(get_db)):
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    total_vehicles = len(vehicles)
    overdue = healthy = warning = 0
    for v in vehicles:
        current_km = (v.get('attributes', {}).get('totalDistance', 0) or 0) / 1000.0
        remainder = current_km % 5000
        if remainder >= 4800:
            overdue += 1
        elif remainder >= 4000:
            warning += 1
        else:
            healthy += 1
    fleet_health_score = round((healthy / total_vehicles) * 100, 1) if total_vehicles > 0 else 100.0

    wo_stats = (await db.execute(text("""
        SELECT
            SUM(CASE WHEN status NOT IN ('Completed','Cancelled') THEN 1 ELSE 0 END) AS active_jobs,
            SUM(CASE WHEN status IN ('Assigned / In Transit','In Progress','Awaiting Approval') THEN 1 ELSE 0 END) AS in_workshop,
            COALESCE(SUM(CASE WHEN status = 'Completed' AND created_at >= date_trunc('month', CURRENT_DATE) THEN total_cost ELSE 0 END), 0) AS month_expense
        FROM work_orders
    """))).mappings().first()

    type_rows = (await db.execute(text("""
        SELECT COALESCE(NULLIF(BTRIM(type),''), 'General Service') AS cat,
               SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS ok_cnt,
               SUM(CASE WHEN status IN ('Assigned / In Transit','In Progress','Awaiting Approval') THEN 1 ELSE 0 END) AS soon_cnt,
               SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END) AS ov_cnt
        FROM work_orders GROUP BY 1 ORDER BY COUNT(id) DESC LIMIT 6
    """))).mappings().all()
    by_type = {r["cat"]: {"ok": int(r["ok_cnt"] or 0), "due_soon": int(r["soon_cnt"] or 0), "overdue": int(r["ov_cnt"] or 0)} for r in type_rows}
    if not by_type:
        by_type = {"Preventive Service": {"ok": healthy, "due_soon": warning, "overdue": overdue}}

    return {
        "kpis": {
            "total_vehicles": total_vehicles,
            "overdue_maintenance": overdue,
            "due_today": int((wo_stats or {}).get("in_workshop") or 0),
            "due_this_week": warning,
            "active_workshop_jobs": int((wo_stats or {}).get("active_jobs") or 0),
            "fleet_health_score": fleet_health_score,
            "in_workshop": int((wo_stats or {}).get("in_workshop") or 0),
            "monthly_expense": round(float((wo_stats or {}).get("month_expense") or 0), 2),
        },
        "fleet_health_summary": {"healthy": healthy, "warning": warning, "critical": overdue, "unknown": 0},
        "maintenance_by_type": by_type,
    }

# ==========================================
# PLANNER & SCHEDULER ROUTES
# ==========================================
from app.api.planner import planner_router
router.include_router(planner_router)

@router.get("/planner/scheduler/upcoming", dependencies=[Depends(require_portal_session)])
async def get_upcoming_maintenance(db: AsyncSession = Depends(get_db)):
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    items = []
    for v in vehicles:
        current_km = (v.get('attributes', {}).get('totalDistance', 0) or 0) / 1000.0
        remainder = current_km % 5000
        if remainder >= 4000 and remainder < 4800:
            km_left = 5000 - remainder
            items.append({
                "vehicle_name": v.get('name') or f"Vehicle {v.get('id')}",
                "type_name": "Oil Change",
                "rule_name": "Every 5000 KM",
                "next_due_date": None,
                "km_remaining": round(km_left, 1),
                "days_remaining": int(km_left / 50), 
                "priority": "high" if km_left < 300 else "medium"
            })
    return {"items": items}

@router.get("/planner/scheduler/overdue", dependencies=[Depends(require_portal_session)])
async def get_overdue_maintenance(db: AsyncSession = Depends(get_db)):
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    items = []
    for v in vehicles:
        current_km = (v.get('attributes', {}).get('totalDistance', 0) or 0) / 1000.0
        remainder = current_km % 5000
        if remainder >= 4800: 
            km_overdue = remainder - 4800
            items.append({
                "vehicle_name": v.get('name') or f"Vehicle {v.get('id')}",
                "type_name": "Oil Change",
                "rule_name": "Every 5000 KM",
                "days_overdue": int(km_overdue / 50) + 1,
                "km_overdue": round(km_overdue, 1),
                "risk_level": "Critical" if km_overdue > 100 else "High"
            })
    return {"items": items}

# ==========================================
# WORKSHOPS (real table: name, address, phone, GPS location, specialties, capacity)
# + nearest-workshop suggestion from the vehicle's live GPS position
# ==========================================
import math


class WorkshopSchema(BaseModel):
    name: str
    address: Optional[str] = None
    phone: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    specialties: Optional[List[str]] = []
    capacity: Optional[int] = 5
    is_active: Optional[bool] = True


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    """Straight-line (great-circle) distance in km."""
    radius = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _to_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_value(source, *keys):
    for key in keys:
        if source.get(key) is not None:
            return source.get(key)
    return None


def _extract_lat_lon(vehicle):
    """Find a usable (lat, lon) in a live vehicle dict (tries several common layouts)."""
    if not isinstance(vehicle, dict):
        return None
    sources = [vehicle, vehicle.get("position"), vehicle.get("last_position"), vehicle.get("attributes")]
    for source in sources:
        if not isinstance(source, dict):
            continue
        lat = _to_float(_first_value(source, "latitude", "lat"))
        lon = _to_float(_first_value(source, "longitude", "lon", "lng"))
        if lat is None or lon is None:
            continue
        if lat == 0 and lon == 0:
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    return None


def _clean_workshop(payload: WorkshopSchema) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Workshop name is required.")
    lat, lon = payload.latitude, payload.longitude
    if (lat is None) != (lon is None):
        raise HTTPException(status_code=400, detail="Give both latitude and longitude (or neither).")
    if lat is not None:
        if not (-90 <= lat <= 90):
            raise HTTPException(status_code=400, detail="Latitude must be between -90 and 90.")
        if not (-180 <= lon <= 180):
            raise HTTPException(status_code=400, detail="Longitude must be between -180 and 180.")
    capacity = payload.capacity if payload.capacity is not None else 5
    if capacity < 1:
        raise HTTPException(status_code=400, detail="Capacity must be at least 1.")
    specs = [str(s).strip() for s in (payload.specialties or []) if str(s).strip()]
    return {
        "name": name,
        "address": (payload.address or "").strip() or None,
        "phone": (payload.phone or "").strip() or None,
        "latitude": lat,
        "longitude": lon,
        "specialties": json.dumps(specs),
        "capacity": capacity,
        "is_active": True if payload.is_active is None else bool(payload.is_active),
    }


def _workshop_row_to_dict(row) -> dict:
    specialties = _safe_json(row["specialties"], [])
    if not isinstance(specialties, list):
        specialties = []
    return {
        "id": row["id"],
        "name": row["name"],
        "address": row["address"] or "",
        "phone": row["phone"] or "",
        "latitude": row["latitude"],
        "longitude": row["longitude"],
        "specialties": specialties,
        "capacity": row["capacity"] or 0,
        "active_jobs": int(row["active_jobs"] or 0),
        "is_active": row["is_active"] is not False,
        "rating": 0.0,
        "source": row["source"] or "manual",
    }


async def _fetch_workshops(db: AsyncSession, include_inactive: bool = False, workshop_id: Optional[int] = None) -> list:
    where = []
    params = {}
    if not include_inactive:
        where.append("ws.is_active IS NOT FALSE")
    if workshop_id is not None:
        where.append("ws.id = :wid")
        params["wid"] = workshop_id
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    result = await db.execute(text(f"""
        SELECT ws.id, ws.name, ws.address, ws.phone, ws.latitude, ws.longitude,
               ws.specialties, ws.capacity, ws.is_active, ws.source,
               (SELECT COUNT(*) FROM work_orders w
                 WHERE w.workshop_id = ws.id AND w.status IS DISTINCT FROM 'Completed') AS active_jobs
        FROM workshops ws
        {where_sql}
        ORDER BY ws.is_active DESC, ws.name
    """), params)
    return [_workshop_row_to_dict(r) for r in result.mappings().all()]


def _specialty_match(specialties: list, job_type: Optional[str]) -> bool:
    jt = (job_type or "").strip().lower()
    if not jt:
        return False
    for spec in specialties:
        sp = str(spec).strip().lower().rstrip("s")
        if sp and (sp in jt or jt in sp):
            return True
    return False


def _age_hours(iso_value):
    """Hours since an ISO timestamp (None if it cannot be read)."""
    if not iso_value:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_value).replace("Z", "+00:00"))
        now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
        return round((now - dt).total_seconds() / 3600.0, 1)
    except Exception:
        return None


async def _lookup_vehicle_position(db: AsyncSession, device_id: Optional[int]):
    """Return (position, position_time, error). position = (lat, lon) or None."""
    if device_id is None:
        return None, None, "No vehicle selected."
    try:
        vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    except Exception as e:
        await db.rollback()
        print(f"[workshops] live vehicle lookup failed: {e}")
        return None, None, "Could not read live vehicle positions."
    for v in vehicles:
        if str(v.get("id")) == str(device_id):
            position = _extract_lat_lon(v)
            if position is None:
                return None, None, "This vehicle has no GPS position right now, so distance cannot be calculated."
            return position, (v.get("positionTime") or v.get("lastUpdate")), None
    return None, None, "Vehicle not found in live data."


async def _rank_workshops(db: AsyncSession, device_id: Optional[int], job_type: Optional[str]) -> dict:
    """Rank active workshops for one vehicle.

    Order: not full first, then specialty match, then nearest (straight-line km), then name.
    Distance needs the vehicle's live GPS position AND the workshop's coordinates.
    """
    position, position_time, position_error = await _lookup_vehicle_position(db, device_id)

    workshops = await _fetch_workshops(db, include_inactive=False)
    items = []
    for ws in workshops:
        distance = None
        if position is not None and ws["latitude"] is not None and ws["longitude"] is not None:
            distance = round(_haversine_km(position[0], position[1], ws["latitude"], ws["longitude"]), 1)
        is_full = ws["capacity"] > 0 and ws["active_jobs"] >= ws["capacity"]
        item = dict(ws)
        item["distance_km"] = distance
        item["is_full"] = is_full
        item["matches_specialty"] = _specialty_match(ws["specialties"], job_type)
        item["suggested"] = False
        items.append(item)

    items.sort(key=lambda i: (
        i["is_full"],
        not i["matches_specialty"],
        i["distance_km"] is None,
        i["distance_km"] if i["distance_km"] is not None else 0,
        i["name"].lower(),
    ))
    if items and not items[0]["is_full"]:
        items[0]["suggested"] = True

    return {
        "vehicle_position": {"lat": position[0], "lon": position[1]} if position else None,
        "position_time": position_time,
        "position_age_hours": _age_hours(position_time),
        "position_error": position_error,
        "distance_note": "Straight-line distance (road distance will be longer).",
        "items": items,
    }


@router.get("/workshops", dependencies=[Depends(require_portal_session)])
async def get_workshops(include_inactive: bool = False, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    return {"items": await _fetch_workshops(db, include_inactive=include_inactive)}


@router.get("/workshops/nearest", dependencies=[Depends(require_portal_session)])
async def get_nearest_workshops(
    vehicle_id: Optional[int] = None,
    job_type: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """vehicle_id = Traccar device id (the same id used by work_orders.vehicle_id)."""
    await ensure_workshop_tables(db)
    return await _rank_workshops(db, vehicle_id, job_type)


@router.post("/workshops", dependencies=[Depends(require_portal_session)])
async def create_workshop(payload: WorkshopSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    data = _clean_workshop(payload)
    result = await db.execute(text("""
        INSERT INTO workshops (name, address, phone, latitude, longitude, specialties, capacity, is_active)
        VALUES (:name, :address, :phone, :latitude, :longitude, :specialties, :capacity, :is_active)
        RETURNING id
    """), data)
    await db.commit()
    return {"status": "success", "workshop_id": result.scalar(), "message": "Workshop added."}


@router.put("/workshops/{workshop_id}", dependencies=[Depends(require_portal_session)])
async def update_workshop(workshop_id: int, payload: WorkshopSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    data = _clean_workshop(payload)
    data["id"] = workshop_id
    result = await db.execute(text("""
        UPDATE workshops
        SET name = :name, address = :address, phone = :phone, latitude = :latitude,
            longitude = :longitude, specialties = :specialties, capacity = :capacity, is_active = :is_active
        WHERE id = :id
        RETURNING id
    """), data)
    updated = result.scalar()
    await db.commit()
    if updated is None:
        raise HTTPException(status_code=404, detail="Workshop not found.")
    return {"status": "success", "message": "Workshop updated."}


@router.delete("/workshops/{workshop_id}", dependencies=[Depends(require_portal_session)])
async def deactivate_workshop(workshop_id: int, db: AsyncSession = Depends(get_db)):
    """Soft delete: the workshop is hidden from new jobs, old jobs keep their history."""
    await ensure_workshop_tables(db)
    result = await db.execute(
        text("UPDATE workshops SET is_active = FALSE WHERE id = :id RETURNING id"), {"id": workshop_id}
    )
    updated = result.scalar()
    await db.commit()
    if updated is None:
        raise HTTPException(status_code=404, detail="Workshop not found.")
    return {"status": "success", "message": "Workshop deactivated."}

# ------------------------------------------
# BACKUP: garages found on the map (OpenStreetMap) around the vehicle
# ------------------------------------------
_OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
_MAP_CACHE = {}
_MAP_CACHE_TTL = 3600  # seconds


def _ssl_context():
    """Use certifi's CA list when available (fixes CERTIFICATE_VERIFY_FAILED on many Windows Pythons)."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _http_json(url: str, form_data: Optional[dict] = None, timeout: int = 12):
    import urllib.parse
    import urllib.request
    body = urllib.parse.urlencode(form_data).encode("utf-8") if form_data else None
    headers = {
        "User-Agent": "FleetAI-Telematics/1.0 (fleet admin portal)",
        "Accept": "application/json, text/plain, */*",
    }
    if body:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _overpass_request(url: str, query: str) -> dict:
    return _http_json(url, {"data": query})


def _build_overpass_query(lat: float, lon: float, radius_m: int) -> str:
    return (
        "[out:json][timeout:8];\n(\n"
        f'  node["shop"="car_repair"](around:{radius_m},{lat},{lon});\n'
        f'  way["shop"="car_repair"](around:{radius_m},{lat},{lon});\n'
        f'  node["shop"="tyres"](around:{radius_m},{lat},{lon});\n'
        f'  way["shop"="tyres"](around:{radius_m},{lat},{lon});\n'
        ");\nout center 30;"
    )


def _parse_map_elements(elements: list, lat: float, lon: float) -> list:
    items = []
    seen = set()
    for el in elements:
        tags = el.get("tags") or {}
        elat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
        elon = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
        if elat is None or elon is None:
            continue
        osm_id = f"{el.get('type')}/{el.get('id')}"
        if osm_id in seen:
            continue
        seen.add(osm_id)
        is_tyres = tags.get("shop") == "tyres"
        name = (tags.get("name") or tags.get("name:en") or tags.get("brand")
                or ("Tyre shop (unnamed)" if is_tyres else "Car repair shop (unnamed)"))
        addr_parts = [tags.get(k) for k in ("addr:housenumber", "addr:street", "addr:suburb", "addr:city") if tags.get(k)]
        items.append({
            "osm_id": osm_id,
            "name": name,
            "address": ", ".join(addr_parts),
            "phone": tags.get("phone") or tags.get("contact:phone") or tags.get("contact:mobile") or "",
            "latitude": elat,
            "longitude": elon,
            "specialties": ["Tires"] if is_tyres else [],
            "distance_km": round(_haversine_km(lat, lon, elat, elon), 1),
        })
    items.sort(key=lambda i: i["distance_km"])
    return items[:10]


def _parse_nominatim(results: list, lat: float, lon: float) -> list:
    items = []
    seen = set()
    for r in results:
        try:
            rlat = float(r.get("lat"))
            rlon = float(r.get("lon"))
        except (TypeError, ValueError):
            continue
        osm_id = f"{r.get('osm_type')}/{r.get('osm_id')}"
        if osm_id in seen:
            continue
        seen.add(osm_id)
        extra = r.get("extratags") or {}
        display = r.get("display_name") or ""
        name = r.get("name") or (display.split(",")[0].strip() if display else "") or "Car repair shop (unnamed)"
        is_tyres = "tyre" in (r.get("type") or "").lower() or "tyre" in name.lower() or "tire" in name.lower()
        items.append({
            "osm_id": osm_id,
            "name": name,
            "address": ", ".join(display.split(",")[1:4]).strip() if display else "",
            "phone": extra.get("phone") or extra.get("contact:phone") or extra.get("contact:mobile") or "",
            "latitude": rlat,
            "longitude": rlon,
            "specialties": ["Tires"] if is_tyres else [],
            "distance_km": round(_haversine_km(lat, lon, rlat, rlon), 1),
        })
    items.sort(key=lambda i: i["distance_km"])
    return items[:10]


async def _nominatim_items(lat: float, lon: float, radius_km: float) -> list:
    import urllib.parse
    radius_km = min(radius_km, 20)
    deg_lat = radius_km / 111.0
    deg_lon = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.2))
    viewbox = f"{lon - deg_lon},{lat + deg_lat},{lon + deg_lon},{lat - deg_lat}"
    results = []
    for index, term in enumerate(("car repair", "tyre shop")):
        if index:
            await asyncio.sleep(1.1)  # Nominatim policy: max 1 request per second
        params = urllib.parse.urlencode({
            "q": term, "format": "jsonv2", "limit": 20, "bounded": 1,
            "viewbox": viewbox, "extratags": 1,
        })
        data = await asyncio.to_thread(_http_json, "https://nominatim.openstreetmap.org/search?" + params, None, 12)
        if isinstance(data, list):
            results.extend(data)
    return _parse_nominatim(results, lat, lon)


async def _overpass_items(lat: float, lon: float, radius_km: float) -> list:
    radius_m = int(min(radius_km, 10) * 1000)   # keep the query small so the free server can answer
    query = _build_overpass_query(lat, lon, radius_m)
    errors = []
    for url in _OVERPASS_URLS:
        try:
            data = await asyncio.to_thread(_overpass_request, url, query)
            return _parse_map_elements(data.get("elements", []), lat, lon)
        except Exception as e:
            print(f"[workshops] overpass failed on {url}: {e!r}")
            errors.append(f"{url.split('/')[2]}: {e}")
    raise RuntimeError("; ".join(errors))


def _with_distance(items: list, lat: float, lon: float) -> list:
    out = []
    for it in items:
        row = dict(it)
        row["distance_km"] = round(_haversine_km(lat, lon, row["latitude"], row["longitude"]), 1)
        out.append(row)
    out.sort(key=lambda i: i["distance_km"])
    return out[:10]


async def _search_map_garages(lat: float, lon: float, radius_km: float) -> list:
    """Ask Nominatim and Overpass AT THE SAME TIME; the first one that returns garages wins."""
    key = (round(lat, 2), round(lon, 2), int(radius_km))
    cached = _MAP_CACHE.get(key)
    if cached and time.time() - cached[0] < _MAP_CACHE_TTL:
        return _with_distance(cached[1], lat, lon)

    jobs = {
        asyncio.create_task(_nominatim_items(lat, lon, radius_km)): "nominatim",
        asyncio.create_task(_overpass_items(lat, lon, radius_km)): "overpass",
    }
    pending = set(jobs)
    errors = []
    any_success = False
    items = []
    while pending and not items:
        done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            try:
                result = task.result()
                any_success = True
                if result:
                    items = result
            except Exception as e:
                print(f"[workshops] {jobs[task]} failed: {e!r}")
                errors.append(f"{jobs[task]}: {e}")
    for task in pending:
        task.cancel()

    if items:
        _MAP_CACHE[key] = (time.time(), items)
        return _with_distance(items, lat, lon)
    if any_success:
        return []   # the map answered, but there are no garages in this area
    reason = "; ".join(errors)[:350]
    raise HTTPException(
        status_code=502,
        detail=f"Map service did not answer in time. Please try again in a minute. Reason: {reason}",
    )


@router.get("/workshops/nearby-map", dependencies=[Depends(require_portal_session)])
async def get_nearby_map_garages(
    vehicle_id: Optional[int] = None,
    radius_km: float = 15,
    db: AsyncSession = Depends(get_db),
):
    """Backup: real garages around the vehicle from OpenStreetMap (not your own workshops)."""
    await ensure_workshop_tables(db)
    position, position_time, error = await _lookup_vehicle_position(db, vehicle_id)
    if position is None:
        raise HTTPException(status_code=400, detail=error or "Vehicle position not available.")
    radius = max(1.0, min(float(radius_km), 50.0))
    items = await _search_map_garages(position[0], position[1], radius)
    return {
        "vehicle_position": {"lat": position[0], "lon": position[1]},
        "position_age_hours": _age_hours(position_time),
        "radius_km": radius,
        "items": items,
        "source": "OpenStreetMap",
        "note": "Map data can be incomplete or outdated. Phone/capacity are often missing - call to confirm before sending the driver.",
    }


class MapWorkshopSchema(BaseModel):
    name: str
    latitude: float
    longitude: float
    address: Optional[str] = None
    phone: Optional[str] = None
    specialties: Optional[List[str]] = []


@router.post("/workshops/from-map", dependencies=[Depends(require_portal_session)])
async def add_workshop_from_map(payload: MapWorkshopSchema, db: AsyncSession = Depends(get_db)):
    """Save a garage found on the map as a workshop so it can be used on a job (and reused later)."""
    await ensure_workshop_tables(db)
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Workshop name is required.")
    if not (-90 <= payload.latitude <= 90 and -180 <= payload.longitude <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates.")

    # Same garage already saved? Reuse it instead of creating a duplicate.
    for w in await _fetch_workshops(db, include_inactive=True):
        if (w["name"] or "").strip().lower() == name.lower() and w["latitude"] is not None:
            if _haversine_km(w["latitude"], w["longitude"], payload.latitude, payload.longitude) < 0.3:
                if not w["is_active"]:
                    await db.execute(text("UPDATE workshops SET is_active = TRUE WHERE id = :id"), {"id": w["id"]})
                    await db.commit()
                return {"status": "success", "workshop_id": w["id"], "already_exists": True,
                        "message": f"{w['name']} is already in your workshops."}

    specs = [str(s).strip() for s in (payload.specialties or []) if str(s).strip()]
    result = await db.execute(text("""
        INSERT INTO workshops (name, address, phone, latitude, longitude, specialties, capacity, is_active, source)
        VALUES (:name, :address, :phone, :lat, :lon, :specs, 5, TRUE, 'map')
        RETURNING id
    """), {
        "name": name, "address": (payload.address or "").strip() or None,
        "phone": (payload.phone or "").strip() or None,
        "lat": payload.latitude, "lon": payload.longitude, "specs": json.dumps(specs),
    })
    await db.commit()
    return {"status": "success", "workshop_id": result.scalar(), "already_exists": False,
            "message": f"{name} added to your workshops (from map). Please verify its details."}

# ==========================================
# PARTS INVENTORY
#   parts_inventory   - the stock list (quantity, minimum level, price, supplier)
#   stock_movements   - every change of a quantity (who, when, why, which job)
#   work_order_parts  - parts used on a job (name and price copied at that moment)
# Stock only goes down when the admin presses "Work Completed" with parts, and it is returned if the
# job is sent back and completed again.
# ==========================================
class PartSchema(BaseModel):
    name: str
    part_number: Optional[str] = None
    category: Optional[str] = None
    unit: Optional[str] = "pcs"
    quantity: Optional[float] = 0        # opening stock (used when the part is created)
    min_level: Optional[float] = 0
    unit_price: Optional[float] = 0
    supplier: Optional[str] = None
    location: Optional[str] = None
    is_active: Optional[bool] = True


class StockMoveSchema(BaseModel):
    movement: str                         # 'in' | 'out' | 'adjust'
    quantity: float                       # in/out: amount; adjust: the counted quantity
    unit_price: Optional[float] = None    # for 'in': new price per unit (optional)
    note: Optional[str] = None


class PartUse(BaseModel):
    part_id: int
    quantity: float


def _qty(value) -> float:
    return round(float(value or 0), 3)


def _text_or_none(value) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def _clean_part(payload: PartSchema) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Part name is required.")
    quantity = _qty(payload.quantity)
    min_level = _qty(payload.min_level)
    price = float(payload.unit_price or 0)
    if quantity < 0 or min_level < 0 or price < 0:
        raise HTTPException(status_code=400, detail="Quantity, minimum level and price cannot be negative.")
    return {
        "name": name,
        "part_number": _text_or_none(payload.part_number),
        "category": _text_or_none(payload.category),
        "unit": _text_or_none(payload.unit) or "pcs",
        "quantity": quantity,
        "min_level": min_level,
        "unit_price": round(price, 2),
        "supplier": _text_or_none(payload.supplier),
        "location": _text_or_none(payload.location),
        "is_active": True if payload.is_active is None else bool(payload.is_active),
    }


def _stock_status(quantity: float, min_level: float) -> str:
    if quantity <= 0:
        return "out"
    if min_level > 0 and quantity <= min_level:
        return "low"
    return "ok"


def _part_row_to_dict(row) -> dict:
    quantity = _qty(row["quantity"])
    min_level = _qty(row["min_level"])
    price = float(row["unit_price"] or 0)
    return {
        "id": row["id"],
        "name": row["name"],
        "part_number": row["part_number"] or "",
        "category": row["category"] or "",
        "unit": row["unit"] or "pcs",
        "quantity": quantity,
        "min_level": min_level,
        "unit_price": price,
        "supplier": row["supplier"] or "",
        "location": row["location"] or "",
        "is_active": row["is_active"] is not False,
        "stock_status": _stock_status(quantity, min_level),
        "stock_value": round(quantity * price, 2),
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
    }


_PART_COLUMNS = ("id, name, part_number, category, unit, quantity, min_level, unit_price, supplier, "
                 "location, is_active, created_at, updated_at")


async def _lock_part(db: AsyncSession, part_id: int):
    """Read one part and lock its row until the transaction ends (two admins cannot overdraw stock)."""
    result = await db.execute(text(f"SELECT {_PART_COLUMNS} FROM parts_inventory WHERE id = :id FOR UPDATE"),
                              {"id": part_id})
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Part not found.")
    return row


async def _record_movement(db: AsyncSession, part_id: int, movement: str, change: float, balance_after: float,
                           unit_price: Optional[float] = None, work_order_id: Optional[int] = None,
                           note: Optional[str] = None, by: str = "admin"):
    await db.execute(text("""
        INSERT INTO stock_movements (part_id, movement_type, quantity, balance_after, unit_price, work_order_id, note, changed_by)
        VALUES (:part_id, :movement, :change, :balance, :price, :wo, :note, :by)
    """), {"part_id": part_id, "movement": movement, "change": change, "balance": balance_after,
           "price": unit_price, "wo": work_order_id, "note": note, "by": by})


async def _part_number_taken(db: AsyncSession, part_number: Optional[str], except_id: Optional[int] = None) -> bool:
    if not part_number:
        return False
    if except_id is None:
        result = await db.execute(
            text("SELECT id FROM parts_inventory WHERE LOWER(part_number) = LOWER(:pn) LIMIT 1"),
            {"pn": part_number},
        )
    else:
        result = await db.execute(
            text("SELECT id FROM parts_inventory WHERE LOWER(part_number) = LOWER(:pn) AND id <> :ex LIMIT 1"),
            {"pn": part_number, "ex": except_id},
        )
    return result.first() is not None


@router.get("/inventory/parts", dependencies=[Depends(require_portal_session)])
async def list_parts(include_inactive: bool = False, q: Optional[str] = None, low_only: bool = False,
                     db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    where = "" if include_inactive else "WHERE is_active IS NOT FALSE"
    result = await db.execute(text(f"SELECT {_PART_COLUMNS} FROM parts_inventory {where} ORDER BY LOWER(name), id"))
    parts = [_part_row_to_dict(r) for r in result.mappings().all()]
    needle = (q or "").strip().lower()
    if needle:
        parts = [p for p in parts if needle in f"{p['name']} {p['part_number']} {p['category']} {p['supplier']}".lower()]
    if low_only:
        parts = [p for p in parts if p["stock_status"] in ("low", "out")]
    active = [p for p in parts if p["is_active"]]
    summary = {
        "total_parts": len(active),
        "low_stock": sum(1 for p in active if p["stock_status"] == "low"),
        "out_of_stock": sum(1 for p in active if p["stock_status"] == "out"),
        "stock_value": round(sum(p["stock_value"] for p in active), 2),
    }
    return {"items": parts, "summary": summary}


@router.post("/inventory/parts", dependencies=[Depends(require_portal_session)])
async def create_part(payload: PartSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    data = _clean_part(payload)
    if await _part_number_taken(db, data["part_number"]):
        raise HTTPException(status_code=400, detail=f"Part number '{data['part_number']}' already exists.")
    result = await db.execute(text("""
        INSERT INTO parts_inventory (name, part_number, category, unit, quantity, min_level, unit_price, supplier, location, is_active)
        VALUES (:name, :part_number, :category, :unit, :quantity, :min_level, :unit_price, :supplier, :location, :is_active)
        RETURNING id
    """), data)
    part_id = result.scalar()
    if data["quantity"] > 0:
        await _record_movement(db, part_id, "initial", data["quantity"], data["quantity"],
                               unit_price=data["unit_price"], note="Opening stock")
    await db.commit()
    return {"status": "success", "part_id": part_id, "message": f"{data['name']} added to inventory."}


@router.put("/inventory/parts/{part_id}", dependencies=[Depends(require_portal_session)])
async def update_part(part_id: int, payload: PartSchema, db: AsyncSession = Depends(get_db)):
    """Edit details. The quantity is NOT changed here: use the stock endpoint so every change is recorded."""
    await ensure_workshop_tables(db)
    data = _clean_part(payload)
    data.pop("quantity")
    if await _part_number_taken(db, data["part_number"], except_id=part_id):
        raise HTTPException(status_code=400, detail=f"Part number '{data['part_number']}' already exists.")
    data["id"] = part_id
    result = await db.execute(text("""
        UPDATE parts_inventory
        SET name = :name, part_number = :part_number, category = :category, unit = :unit, min_level = :min_level,
            unit_price = :unit_price, supplier = :supplier, location = :location, is_active = :is_active,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = :id
        RETURNING id
    """), data)
    updated = result.scalar()
    await db.commit()
    if updated is None:
        raise HTTPException(status_code=404, detail="Part not found.")
    return {"status": "success", "message": "Part updated."}


@router.delete("/inventory/parts/{part_id}", dependencies=[Depends(require_portal_session)])
async def deactivate_part(part_id: int, db: AsyncSession = Depends(get_db)):
    """Soft delete: hidden from the Work Completed form, history and old jobs stay."""
    await ensure_workshop_tables(db)
    result = await db.execute(
        text("UPDATE parts_inventory SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING id"),
        {"id": part_id},
    )
    updated = result.scalar()
    await db.commit()
    if updated is None:
        raise HTTPException(status_code=404, detail="Part not found.")
    return {"status": "success", "message": "Part deactivated."}


@router.post("/inventory/parts/{part_id}/stock", dependencies=[Depends(require_portal_session)])
async def change_part_stock(part_id: int, payload: StockMoveSchema, db: AsyncSession = Depends(get_db)):
    """Stock in (received), stock out (damage, loss) or a stock count (set the real quantity)."""
    await ensure_workshop_tables(db)
    movement = (payload.movement or "").strip().lower()
    if movement not in ("in", "out", "adjust"):
        raise HTTPException(status_code=400, detail="movement must be 'in', 'out' or 'adjust'.")
    amount = _qty(payload.quantity)
    if movement in ("in", "out") and amount <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be greater than 0.")
    if movement == "adjust" and amount < 0:
        raise HTTPException(status_code=400, detail="Counted quantity cannot be negative.")
    note = _text_or_none(payload.note)
    if movement in ("out", "adjust") and (not note or len(note) < 3):
        raise HTTPException(status_code=400, detail="Please write a short reason (for example 'damaged' or 'stock count').")
    if payload.unit_price is not None and payload.unit_price < 0:
        raise HTTPException(status_code=400, detail="Price cannot be negative.")

    row = await _lock_part(db, part_id)
    old = _qty(row["quantity"])
    if movement == "in":
        new_qty, change = _qty(old + amount), amount
    elif movement == "out":
        if amount > old:
            raise HTTPException(status_code=400, detail=f"Cannot remove {amount:g}: only {old:g} {row['unit'] or 'pcs'} in stock.")
        new_qty, change = _qty(old - amount), -amount
    else:
        new_qty, change = amount, _qty(amount - old)
        if change == 0:
            raise HTTPException(status_code=400, detail="Counted quantity equals the current stock: nothing to change.")

    if movement == "in" and payload.unit_price is not None:
        await db.execute(text("UPDATE parts_inventory SET quantity = :q, unit_price = :p, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                         {"q": new_qty, "p": round(float(payload.unit_price), 2), "id": part_id})
    else:
        await db.execute(text("UPDATE parts_inventory SET quantity = :q, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                         {"q": new_qty, "id": part_id})
    await _record_movement(db, part_id, movement, change, new_qty,
                           unit_price=payload.unit_price if movement == "in" else None, note=note)
    await db.commit()
    return {"status": "success", "quantity": new_qty,
            "stock_status": _stock_status(new_qty, _qty(row["min_level"])),
            "message": f"{row['name']}: stock is now {new_qty:g} {row['unit'] or 'pcs'}."}


def _movement_row_to_dict(row) -> dict:
    wo_id = row["work_order_id"]
    return {
        "id": row["id"],
        "part_id": row["part_id"],
        "part_name": row["part_name"],
        "movement": row["movement_type"],
        "quantity": _qty(row["quantity"]),
        "balance_after": _qty(row["balance_after"]),
        "unit_price": row["unit_price"],
        "work_order_id": wo_id,
        "work_order_label": f"WO-{wo_id}" if wo_id else None,
        "note": row["note"] or "",
        "changed_by": row["changed_by"] or "",
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@router.get("/inventory/parts/{part_id}/movements", dependencies=[Depends(require_portal_session)])
async def get_part_movements(part_id: int, limit: int = 200, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    limit = max(1, min(limit, 500))
    result = await db.execute(text("""
        SELECT m.id, m.part_id, p.name AS part_name, m.movement_type, m.quantity, m.balance_after, m.unit_price,
               m.work_order_id, m.note, m.changed_by, m.created_at
        FROM stock_movements m LEFT JOIN parts_inventory p ON p.id = m.part_id
        WHERE m.part_id = :id ORDER BY m.id DESC LIMIT :limit
    """), {"id": part_id, "limit": limit})
    return {"items": [_movement_row_to_dict(r) for r in result.mappings().all()]}


@router.get("/inventory/movements", dependencies=[Depends(require_portal_session)])
async def get_recent_movements(limit: int = 100, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    limit = max(1, min(limit, 500))
    result = await db.execute(text("""
        SELECT m.id, m.part_id, p.name AS part_name, m.movement_type, m.quantity, m.balance_after, m.unit_price,
               m.work_order_id, m.note, m.changed_by, m.created_at
        FROM stock_movements m LEFT JOIN parts_inventory p ON p.id = m.part_id
        ORDER BY m.id DESC LIMIT :limit
    """), {"limit": limit})
    return {"items": [_movement_row_to_dict(r) for r in result.mappings().all()]}


# ---------- parts used on a work order ----------
async def _load_job_parts(db: AsyncSession) -> dict:
    """{work_order_id: [used part lines]}"""
    result = await db.execute(text(
        "SELECT work_order_id, part_id, part_name, part_number, quantity, unit_price, line_total "
        "FROM work_order_parts ORDER BY id"
    ))
    lines = {}
    for r in result.mappings().all():
        lines.setdefault(r["work_order_id"], []).append({
            "part_id": r["part_id"], "name": r["part_name"], "part_number": r["part_number"] or "",
            "quantity": _qty(r["quantity"]), "unit_price": float(r["unit_price"] or 0),
            "line_total": round(float(r["line_total"] or 0), 2),
        })
    return lines


async def _release_job_parts(db: AsyncSession, work_order_id: int):
    """Give back the parts a job used before (the job was sent back and is being completed again)."""
    result = await db.execute(
        text("SELECT part_id, quantity FROM work_order_parts WHERE work_order_id = :wo ORDER BY part_id"),
        {"wo": work_order_id},
    )
    for line in result.mappings().all():
        row = await _lock_part(db, line["part_id"])
        new_qty = _qty(_qty(row["quantity"]) + _qty(line["quantity"]))
        await db.execute(text("UPDATE parts_inventory SET quantity = :q, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                         {"q": new_qty, "id": line["part_id"]})
        await _record_movement(db, line["part_id"], "job_return", _qty(line["quantity"]), new_qty,
                               work_order_id=work_order_id, note="Returned: job was re-opened", by="system")
    await db.execute(text("DELETE FROM work_order_parts WHERE work_order_id = :wo"), {"wo": work_order_id})


async def _consume_parts(db: AsyncSession, work_order_id: int, parts: list):
    """Take the parts out of stock for this job. Returns (stock_total, parts_now_low)."""
    merged = {}
    for item in parts or []:
        qty = _qty(item.quantity)
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Each part quantity must be greater than 0.")
        merged[item.part_id] = _qty(merged.get(item.part_id, 0) + qty)

    total = 0.0
    low = []
    for part_id in sorted(merged):                      # fixed order, so two jobs cannot deadlock
        qty = merged[part_id]
        row = await _lock_part(db, part_id)
        if row["is_active"] is False:
            raise HTTPException(status_code=400, detail=f"{row['name']} is deactivated.")
        available = _qty(row["quantity"])
        if qty > available:
            raise HTTPException(
                status_code=400,
                detail=f"Not enough stock for {row['name']}: {available:g} {row['unit'] or 'pcs'} available, {qty:g} needed.",
            )
        new_qty = _qty(available - qty)
        price = float(row["unit_price"] or 0)
        line_total = round(qty * price, 2)
        await db.execute(text("UPDATE parts_inventory SET quantity = :q, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                         {"q": new_qty, "id": part_id})
        await _record_movement(db, part_id, "job_use", -qty, new_qty, unit_price=price,
                               work_order_id=work_order_id, note=f"Used on WO-{work_order_id}")
        await db.execute(text("""
            INSERT INTO work_order_parts (work_order_id, part_id, part_name, part_number, quantity, unit_price, line_total)
            VALUES (:wo, :pid, :name, :pn, :qty, :price, :total)
        """), {"wo": work_order_id, "pid": part_id, "name": row["name"], "pn": row["part_number"],
               "qty": qty, "price": price, "total": line_total})
        total += line_total
        status = _stock_status(new_qty, _qty(row["min_level"]))
        if status in ("low", "out"):
            low.append({"part_id": part_id, "name": row["name"], "quantity": new_qty,
                        "min_level": _qty(row["min_level"]), "unit": row["unit"] or "pcs", "status": status})
    return round(total, 2), low


# ==========================================
# WORKSHOP JOB ROUTES
# ==========================================
# Job life-cycle (ONE legal path):
#   Pending           --(driver: pre-inspection)-->        In Transit
#   In Transit        --(driver: check-in)-->              In Progress
#   In Progress       --(admin: work completed)-->         Ready for Pickup
#   Ready for Pickup  --(driver: post-inspection PASS)-->  Awaiting Approval
#   Ready for Pickup  --(driver: post-inspection FAIL)-->  In Progress (sent back to workshop)
#   Awaiting Approval --(admin: approve)-->                Completed
#   Awaiting Approval --(admin: reject)-->                 In Progress
import json

ST_PENDING = "Pending"
ST_TRANSIT = "In Transit"
ST_PROGRESS = "In Progress"
ST_READY = "Ready for Pickup"
ST_AWAITING = "Awaiting Approval"
ST_COMPLETED = "Completed"


def _real_id(job_id) -> int:
    try:
        return parse_job_id(job_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"Invalid job id: {job_id}")


async def _get_job_status(db: AsyncSession, real_id: int) -> str:
    result = await db.execute(text("SELECT status FROM work_orders WHERE id = :id"), {"id": real_id})
    row = result.first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Job WO-{real_id} not found.")
    return row[0] or ""


def _require_status(current: str, allowed: list, action: str):
    if current not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot {action}: job is '{current}' (needs: {' / '.join(allowed)}).",
        )


def _check_media_sizes(photos, signature=None):
    """Reject oversized pictures early (HTTP 413) instead of storing them."""
    photos = photos or []
    if len(photos) > 6:
        raise HTTPException(status_code=400, detail="Too many photos (max 6).")
    for photo in photos:
        if isinstance(photo, str) and len(photo) > MAX_IMAGE_PAYLOAD_CHARS:
            raise HTTPException(status_code=413, detail="A photo is too large (max ~1.5 MB each).")
    if isinstance(signature, str) and len(signature) > MAX_IMAGE_PAYLOAD_CHARS:
        raise HTTPException(status_code=413, detail="signature is too large (max ~1.5 MB image).")


def _fmt_time(dt) -> str:
    return dt.strftime("%d %b, %I:%M %p") if dt else "--"


async def _log_status(db: AsyncSession, work_order_id: int, from_status: Optional[str], to_status: str,
                      reason: Optional[str] = None, by: str = "system"):
    """Record one status change (no commit: the caller commits together with the status update)."""
    await db.execute(text("""
        INSERT INTO status_history (work_order_id, from_status, to_status, changed_by, reason)
        VALUES (:wo, :frm, :to, :by, :reason)
    """), {"wo": work_order_id, "frm": from_status, "to": to_status, "by": by, "reason": reason})


async def _load_status_times(db: AsyncSession) -> dict:
    """{work_order_id: {status: latest time the job entered that status}}"""
    result = await db.execute(text(
        "SELECT work_order_id, to_status, changed_at FROM status_history ORDER BY id ASC"
    ))
    times = {}
    for r in result.mappings().all():
        times.setdefault(r["work_order_id"], {})[r["to_status"]] = r["changed_at"]
    return times


async def _load_inspection_maps(db: AsyncSession):
    """Latest pre and post inspection per work order (no images, only counts)."""
    result = await db.execute(text("""
        SELECT work_order_id, type, odometer, issues, pass_status, created_at,
               CASE WHEN jsonb_typeof(photos) = 'array' THEN jsonb_array_length(photos) ELSE 0 END AS photos_count
        FROM inspections
        WHERE work_order_id IS NOT NULL
        ORDER BY id ASC
    """))
    pre_map, post_map = {}, {}
    for r in result.mappings().all():
        kind = (r["type"] or "").lower()
        if kind == "pre":
            pre_map[r["work_order_id"]] = r
        elif kind == "post":
            post_map[r["work_order_id"]] = r
    return pre_map, post_map


class WorkOrderCreateSchema(BaseModel):
    vehicle_id: int
    driver_id: int
    workshop_id: Optional[int] = None
    workshop_name: Optional[str] = None   # legacy callers only
    service_type: str
    priority: str

@router.post("/workshop/jobs", dependencies=[Depends(require_portal_session)])
async def create_work_order(payload: WorkOrderCreateSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    workshop_id = None
    workshop_name = "Unassigned"
    if payload.workshop_id is not None:
        found = await _fetch_workshops(db, include_inactive=True, workshop_id=payload.workshop_id)
        if not found:
            raise HTTPException(status_code=400, detail="Workshop not found.")
        if not found[0]["is_active"]:
            raise HTTPException(status_code=400, detail="This workshop is deactivated.")
        workshop_id = found[0]["id"]
        workshop_name = found[0]["name"]
    elif payload.workshop_name and payload.workshop_name.strip():
        workshop_name = payload.workshop_name.strip()

    result = await db.execute(text("""
        INSERT INTO work_orders (vehicle_id, driver_id, workshop_id, workshop_name, type, priority, status)
        VALUES (:vehicle_id, :driver_id, :workshop_id, :workshop_name, :type, :priority, 'Pending')
        RETURNING id
    """), {
        "vehicle_id": payload.vehicle_id, "driver_id": payload.driver_id,
        "workshop_id": workshop_id, "workshop_name": workshop_name,
        "type": payload.service_type, "priority": payload.priority
    })
    new_id = result.scalar()
    await _log_status(db, new_id, None, ST_PENDING, by="admin")
    await db.commit()
    return {"status": "success", "job_id": new_id, "workshop": workshop_name, "message": "Work Order created successfully."}

@router.get("/workshop/jobs", dependencies=[Depends(require_portal_session)])
async def get_workshop_jobs(db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"jobs": [], "items": []}
    await ensure_technician_tables(db)
    result = await db.execute(text("""
        SELECT w.id, w.vehicle_id, w.technician_id, w.technician_name, w.driver_id, w.workshop_id, w.workshop_name, w.type, w.status, w.priority,
               w.total_cost, w.labour_cost, w.parts_cost, w.work_notes, w.created_at, w.reject_reason,
               COALESCE(CASE WHEN sh.to_status = w.status THEN sh.changed_at END, w.created_at) AS status_since,
               EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP::timestamp
                   - COALESCE(CASE WHEN sh.to_status = w.status THEN sh.changed_at END, w.created_at))) / 3600.0 AS age_hours,
               v.registration as vehicle_name, d.name as driver_name,
               ws.name AS ws_name, ws.address AS ws_address, ws.phone AS ws_phone
        FROM work_orders w
        LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = w.vehicle_id
        LEFT JOIN business.driver d ON d.id = w.driver_id
        LEFT JOIN workshops ws ON ws.id = w.workshop_id
        LEFT JOIN LATERAL (
            SELECT h.changed_at, h.to_status FROM status_history h
            WHERE h.work_order_id = w.id ORDER BY h.id DESC LIMIT 1
        ) sh ON TRUE
        WHERE (:sids_null OR w.vehicle_id = ANY(:sids))
        ORDER BY w.created_at DESC
    """), {"sids_null": sids is None, "sids": sids or []})
    rows = result.mappings().all()
    pre_map, post_map = await _load_inspection_maps(db)
    status_times = await _load_status_times(db)
    parts_by_job = await _load_job_parts(db)

    jobs_list = []
    for row in rows:
        status = row['status'] or ""
        pre = pre_map.get(row['id'])
        post = post_map.get(row['id'])
        at_workshop = status in [ST_PROGRESS, ST_READY, ST_AWAITING, ST_COMPLETED]
        work_done = status in [ST_READY, ST_AWAITING, ST_COMPLETED]
        post_done = bool(post) and status in [ST_AWAITING, ST_COMPLETED]

        labour = row['labour_cost'] or 0
        parts_cost = row['parts_cost'] or 0
        notes = row['work_notes'] or ""
        parts_used = parts_by_job.get(row['id'], [])
        stock_total = sum(p["line_total"] for p in parts_used)
        other_parts = max(0.0, parts_cost - stock_total)
        work_log = None
        if labour or parts_cost or notes or parts_used:
            chips = []
            if labour:
                chips.append(f"Labour: Rs. {labour:,.0f}")
            for p in parts_used:
                chips.append(f"{p['name']} x{p['quantity']:g} = Rs. {p['line_total']:,.0f}")
            if other_parts > 0.5:
                chips.append(f"Other parts: Rs. {other_parts:,.0f}")
            work_log = {"parts": chips, "description": notes,
                        "labour_cost": labour, "parts_cost": parts_cost,
                        "stock_parts_cost": round(stock_total, 2), "other_parts_cost": round(other_parts, 2)}

        jobs_list.append({
            "id": f"WO-{row['id']}", "db_id": row['id'],
            "vehicle": row['vehicle_name'] or f"Vehicle {row['vehicle_id']}",
            "vehicle_id": row['vehicle_id'],
            "driver": row['driver_name'] or "Unassigned", "technician_id": row.get('technician_id'), "technician": row.get('technician_name') or "Unassigned",
            "workshop_id": row['workshop_id'],
            "workshop": row['ws_name'] or row['workshop_name'] or "Unassigned",
            "workshop_address": row['ws_address'] or "",
            "workshop_phone": row['ws_phone'] or "",
            "status": status,
            "priority": row['priority'],
            "type": row['type'],
            "status_since": row['status_since'].isoformat() if row['status_since'] else None,
            "age_hours": round(float(row['age_hours']), 1) if row['age_hours'] is not None else None,
            "reject_reason": row['reject_reason'],
            "parts_used": parts_used,
            "cost": row['total_cost'] or 0.0,
            "date": row['created_at'].isoformat() if row['created_at'] else datetime.now().isoformat(),
            "timeline": [
                {"step": "Job Created", "time": _fmt_time(row['created_at']), "done": True},
                {"step": "Pre-Inspection Done", "time": _fmt_time(pre['created_at']) if pre else "--", "done": pre is not None},
                {"step": "Arrived at Workshop", "time": _fmt_time(status_times.get(row['id'], {}).get(ST_PROGRESS)) if at_workshop else "--", "done": at_workshop},
                {"step": "Work Completed", "time": _fmt_time(status_times.get(row['id'], {}).get(ST_READY)) if work_done else "--", "done": work_done},
                {"step": "Post-Inspection (Driver)", "time": _fmt_time(post['created_at']) if post_done else "--", "done": post_done},
            ],
            "inspection": {
                "pre": {
                    "odometer": (pre['odometer'] or 0) if pre else 0,
                    "issues": (pre['issues'] or "No issues noted") if pre else "Not submitted yet",
                    "photos": int(pre['photos_count'] or 0) if pre else 0,
                },
                "post": ({
                    "odometer": post['odometer'] or 0,
                    "issues": post['issues'] or "",
                    "notes": post['issues'] or "",
                    "pass_status": post['pass_status'],
                    "photos": int(post['photos_count'] or 0),
                } if post else None),
            },
            "workLog": work_log
        })
    return {"jobs": jobs_list}

@router.get("/workshop/dashboard", dependencies=[Depends(require_portal_session)])
async def get_workshop_dashboard(db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"kpis": {"active_jobs": 0, "pending_jobs": 0, "completed_jobs": 0, "vehicles_in_workshop": 0, "total_maintenance_cost": 0.0, "low_stock_parts": 0}}
    result = await db.execute(text("SELECT status, total_cost FROM work_orders WHERE (:sids_null OR vehicle_id = ANY(:sids))"), {"sids_null": sids is None, "sids": sids or []})
    rows = result.mappings().all()
    active = sum(1 for r in rows if r['status'] in [ST_PROGRESS, ST_TRANSIT, ST_READY])
    pending = sum(1 for r in rows if r['status'] in [ST_PENDING, ST_AWAITING])
    completed = sum(1 for r in rows if r['status'] == ST_COMPLETED)
    total_cost = sum(r['total_cost'] or 0.0 for r in rows if r['status'] == ST_COMPLETED)
    low_stock_parts = 0
    try:
        stock = await db.execute(text(
            "SELECT COUNT(*) FROM parts_inventory WHERE is_active IS NOT FALSE "
            "AND (quantity <= 0 OR (min_level > 0 AND quantity <= min_level))"
        ))
        low_stock_parts = int(stock.scalar() or 0)
    except Exception as e:
        await db.rollback()
        print(f"[inventory] low stock count failed: {e}")
    return {"kpis": {"active_jobs": active, "pending_jobs": pending, "completed_jobs": completed, "vehicles_in_workshop": active, "total_maintenance_cost": total_cost, "low_stock_parts": low_stock_parts}}

class WorkCompleteSchema(BaseModel):
    labour_cost: Optional[float] = 0
    parts_cost: Optional[float] = 0          # OTHER parts cost (parts that are not taken from stock)
    notes: Optional[str] = None
    parts: Optional[List[PartUse]] = []       # parts taken from the inventory


class AssignWorkshopSchema(BaseModel):
    workshop_id: int


@router.post("/workshop/jobs/{job_id}/mark-complete", dependencies=[Depends(require_portal_session)])
async def mark_workshop_job_complete(
    job_id: str,
    payload: Optional[WorkCompleteSchema] = None,
    db: AsyncSession = Depends(get_db),
):
    """Admin/mechanic: repair work is finished (costs + parts). Driver can now do the post-inspection.

    Parts taken from the inventory leave the stock here, in the same transaction as the status change.
    """
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_PROGRESS], "mark work as completed")

    labour = float((payload.labour_cost if payload else 0) or 0)
    other_parts = float((payload.parts_cost if payload else 0) or 0)
    notes = ((payload.notes if payload else None) or "").strip() or None
    if labour < 0 or other_parts < 0:
        raise HTTPException(status_code=400, detail="Costs cannot be negative.")

    try:
        await _release_job_parts(db, real_id)
        stock_total, low_stock = await _consume_parts(db, real_id, (payload.parts if payload else []) or [])
    except HTTPException:
        await db.rollback()          # nothing is taken from stock if any part is refused
        raise

    parts_cost = round(other_parts + stock_total, 2)
    await db.execute(text("""
        UPDATE work_orders
        SET status = :s, labour_cost = :labour, parts_cost = :parts, total_cost = :total, work_notes = :notes,
            reject_reason = NULL
        WHERE id = :id
    """), {"s": ST_READY, "labour": labour, "parts": parts_cost, "total": labour + parts_cost,
           "notes": notes, "id": real_id})
    await _log_status(db, real_id, current, ST_READY, reason=notes, by="admin")
    await db.commit()
    return {"status": "success", "total_cost": labour + parts_cost, "parts_total": parts_cost,
            "stock_parts_total": stock_total, "low_stock": low_stock,
            "message": f"Job WO-{real_id} is Ready for Pickup. Driver can start post-inspection."}


@router.get("/workshop/jobs/{job_id}/suggest-workshops", dependencies=[Depends(require_portal_session)])
async def suggest_workshops_for_job(job_id: str, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    result = await db.execute(text("SELECT vehicle_id, type FROM work_orders WHERE id = :id"), {"id": real_id})
    row = result.first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Job WO-{real_id} not found.")
    return await _rank_workshops(db, row[0], row[1])


@router.post("/workshop/jobs/{job_id}/assign-workshop", dependencies=[Depends(require_portal_session)])
async def assign_workshop_to_job(job_id: str, payload: AssignWorkshopSchema, db: AsyncSession = Depends(get_db)):
    """Choose (or change) the workshop. Only allowed before the driver starts the job."""
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_PENDING], "change the workshop")
    found = await _fetch_workshops(db, include_inactive=True, workshop_id=payload.workshop_id)
    if not found:
        raise HTTPException(status_code=400, detail="Workshop not found.")
    if not found[0]["is_active"]:
        raise HTTPException(status_code=400, detail="This workshop is deactivated.")
    await db.execute(
        text("UPDATE work_orders SET workshop_id = :wid, workshop_name = :wname WHERE id = :id"),
        {"wid": found[0]["id"], "wname": found[0]["name"], "id": real_id},
    )
    await db.commit()
    return {"status": "success", "workshop": found[0]["name"],
            "message": f"Job WO-{real_id} assigned to {found[0]['name']}."}

class AssignDriverSchema(BaseModel):
    driver_id: int

@router.get("/workshop/drivers", dependencies=[Depends(require_portal_session)])
async def list_workshop_drivers(q: str = "", db: AsyncSession = Depends(get_db)):
    term = f"%{q.strip()}%"
    rows = (await db.execute(text("SELECT id, name, phone FROM business.driver WHERE (:q = '%%' OR name ILIKE :q OR COALESCE(phone,'') ILIKE :q) ORDER BY name ASC LIMIT 200"), {"q": term})).mappings().all()
    return [dict(r) for r in rows]

@router.post("/workshop/jobs/{job_id}/assign-driver", dependencies=[Depends(require_portal_session)])
async def assign_driver_to_job(job_id: str, payload: AssignDriverSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    drv = (await db.execute(text("SELECT id, name FROM business.driver WHERE id = :did"), {"did": payload.driver_id})).mappings().first()
    if not drv: raise HTTPException(status_code=404, detail="Driver not found.")
    await db.execute(text("UPDATE work_orders SET driver_id = :did WHERE id = :id"), {"did": drv["id"], "id": real_id})
    await db.commit()
    return {"status": "success", "driver": drv["name"], "message": f"Job WO-{real_id} assigned to {drv['name']}."}

class TechnicianIn(BaseModel):
    name: str
    phone: Optional[str] = ""
    specialty: str = "General Service"
    workshop_id: Optional[int] = None
    hourly_rate: float = 0
    certification: Optional[str] = ""
    status: str = "Available"
    notes: Optional[str] = ""

class TechnicianPatch(BaseModel):
    status: Optional[str] = None
    specialty: Optional[str] = None
    workshop_id: Optional[int] = None
    hourly_rate: Optional[float] = None
    phone: Optional[str] = None

class AssignTechSchema(BaseModel):
    technician_id: int

async def ensure_technician_tables(db: AsyncSession):
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.workshop_technicians (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, phone VARCHAR(40), specialty VARCHAR(80) DEFAULT 'General Service', workshop_id INTEGER, hourly_rate NUMERIC(10,2) DEFAULT 0, certification VARCHAR(120), status VARCHAR(30) DEFAULT 'Available', notes TEXT, created_at TIMESTAMP DEFAULT NOW())"))
    await db.execute(text("ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS technician_id INTEGER, ADD COLUMN IF NOT EXISTS technician_name VARCHAR(120)"))
    await db.commit()

@router.get("/workshop/technicians", dependencies=[Depends(require_portal_session)])
async def list_workshop_technicians(db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    await ensure_technician_tables(db)
    sql = text("SELECT t.*, ws.name AS workshop_name, COALESCE(SUM(CASE WHEN w.status NOT IN ('Completed','Cancelled') THEN 1 ELSE 0 END),0) AS active_jobs, COALESCE(SUM(CASE WHEN w.status = 'Completed' THEN 1 ELSE 0 END),0) AS completed_jobs FROM business.workshop_technicians t LEFT JOIN workshops ws ON ws.id = t.workshop_id LEFT JOIN work_orders w ON w.technician_id = t.id GROUP BY t.id, ws.name ORDER BY t.name ASC")
    techs = [dict(r) for r in (await db.execute(sql)).mappings().all()]
    for x in techs:
        x["hourly_rate"] = float(x.get("hourly_rate") or 0)
        x["active_jobs"] = int(x.get("active_jobs") or 0)
        x["completed_jobs"] = int(x.get("completed_jobs") or 0)
    ws_rows = [dict(r) for r in (await db.execute(text("SELECT id, name FROM workshops WHERE COALESCE(is_active, TRUE) = TRUE ORDER BY name ASC"))).mappings().all()]
    kpis = {"total": len(techs), "available": sum(1 for x in techs if x["status"] == "Available"), "busy": sum(1 for x in techs if x["status"] == "Busy"), "active_jobs": sum(x["active_jobs"] for x in techs)}
    return {"kpis": kpis, "technicians": techs, "workshops": ws_rows}

@router.post("/workshop/technicians", dependencies=[Depends(require_portal_session)])
async def create_workshop_technician(payload: TechnicianIn, db: AsyncSession = Depends(get_db)):
    await ensure_technician_tables(db)
    if not payload.name.strip(): raise HTTPException(400, "Technician name is required")
    tid = (await db.execute(text("INSERT INTO business.workshop_technicians (name, phone, specialty, workshop_id, hourly_rate, certification, status, notes) VALUES (:n,:ph,:sp,:wid,:hr,:cert,:st,:nt) RETURNING id"), {"n": payload.name.strip(), "ph": payload.phone or "", "sp": payload.specialty, "wid": payload.workshop_id, "hr": payload.hourly_rate, "cert": payload.certification or "", "st": payload.status, "nt": payload.notes or ""})).scalar_one()
    await db.commit()
    return {"status": "created", "id": tid}

@router.patch("/workshop/technicians/{tech_id}", dependencies=[Depends(require_portal_session)])
async def update_workshop_technician(tech_id: int, payload: TechnicianPatch, db: AsyncSession = Depends(get_db)):
    await ensure_technician_tables(db)
    if payload.status is not None:
        await db.execute(text("UPDATE business.workshop_technicians SET status = :st WHERE id = :id"), {"st": payload.status, "id": tech_id})
    if payload.specialty is not None:
        await db.execute(text("UPDATE business.workshop_technicians SET specialty = :sp WHERE id = :id"), {"sp": payload.specialty, "id": tech_id})
    if payload.workshop_id is not None:
        await db.execute(text("UPDATE business.workshop_technicians SET workshop_id = :wid WHERE id = :id"), {"wid": payload.workshop_id or None, "id": tech_id})
    if payload.hourly_rate is not None:
        await db.execute(text("UPDATE business.workshop_technicians SET hourly_rate = :hr WHERE id = :id"), {"hr": payload.hourly_rate, "id": tech_id})
    if payload.phone is not None:
        await db.execute(text("UPDATE business.workshop_technicians SET phone = :ph WHERE id = :id"), {"ph": payload.phone, "id": tech_id})
    await db.commit()
    return {"status": "updated", "id": tech_id}

@router.delete("/workshop/technicians/{tech_id}", dependencies=[Depends(require_portal_session)])
async def delete_workshop_technician(tech_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_technician_tables(db)
    await db.execute(text("UPDATE work_orders SET technician_id = NULL, technician_name = NULL WHERE technician_id = :id"), {"id": tech_id})
    await db.execute(text("DELETE FROM business.workshop_technicians WHERE id = :id"), {"id": tech_id})
    await db.commit()
    return {"status": "deleted", "id": tech_id}

@router.post("/workshop/jobs/{job_id}/assign-technician", dependencies=[Depends(require_portal_session)])
async def assign_technician_to_job(job_id: str, payload: AssignTechSchema, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    await ensure_technician_tables(db)
    real_id = _real_id(job_id)
    tech = (await db.execute(text("SELECT id, name FROM business.workshop_technicians WHERE id = :tid"), {"tid": payload.technician_id})).mappings().first()
    if not tech: raise HTTPException(404, "Technician not found")
    await db.execute(text("UPDATE work_orders SET technician_id = :tid, technician_name = :tname WHERE id = :id"), {"tid": tech["id"], "tname": tech["name"], "id": real_id})
    await db.execute(text("UPDATE business.workshop_technicians SET status = 'Busy' WHERE id = :tid AND status = 'Available'"), {"tid": tech["id"]})
    await db.commit()
    return {"status": "success", "technician": tech["name"], "message": f"Job WO-{real_id} assigned to technician {tech['name']}."}

@router.post("/workshop/jobs/{job_id}/approve", dependencies=[Depends(require_portal_session)])
async def approve_workshop_job(job_id: str, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_AWAITING], "approve")
    await db.execute(text("UPDATE work_orders SET status = :s WHERE id = :id"), {"s": ST_COMPLETED, "id": real_id})
    await _log_status(db, real_id, current, ST_COMPLETED, by="admin")
    from app.api.planner import reset_planner_on_job_complete
    await reset_planner_on_job_complete(db, real_id)
    await db.commit()
    return {"status": "success", "message": f"Job {real_id} approved."}

class RejectSchema(BaseModel):
    reason: Optional[str] = None


@router.post("/workshop/jobs/{job_id}/reject", dependencies=[Depends(require_portal_session)])
async def reject_workshop_job(job_id: str, payload: Optional[RejectSchema] = None, db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_AWAITING], "reject")
    reason = ((payload.reason if payload else None) or "").strip() or None
    await db.execute(
        text("UPDATE work_orders SET status = :s, reject_reason = :reason WHERE id = :id"),
        {"s": ST_PROGRESS, "reason": reason, "id": real_id},
    )
    await _log_status(db, real_id, current, ST_PROGRESS, reason=reason, by="admin")
    await db.commit()
    return {"status": "success", "message": f"Job {real_id} rejected and sent back to workshop."}

@router.get("/workshop/drivers", dependencies=[Depends(require_portal_session)])
async def get_drivers_list(db: AsyncSession = Depends(get_db)):
    try:
        result = await db.execute(text("SELECT id, name FROM business.driver"))
        rows = result.mappings().all()
        return {"drivers": [{"id": r["id"], "name": r["name"]} for r in rows]}
    except Exception as e:
        return {"drivers": []}

# ==========================================
# DRIVER APP APIs
# ==========================================
class PreInspectionPayload(BaseModel):
    odometer: float
    issues: str
    checklist: Optional[dict] = {}   # e.g. {"brakes": "ok", "lights": "ok", "tyres": "issue"}
    photos: Optional[List[str]] = []

class PostInspectionPayload(BaseModel):
    odometer: float
    pass_status: bool
    notes: str
    checklist: Optional[dict] = {}
    photos: Optional[List[str]] = []
    signature_url: Optional[str] = None  # Digital signature image URL (Base64 or S3)

async def _assert_driver_owns_job(db: AsyncSession, real_id: int, driver: Driver):
    row = (await db.execute(
        text("SELECT w.driver_id, d.name AS driver_name FROM work_orders w LEFT JOIN business.driver d ON d.id = w.driver_id WHERE w.id = :id"),
        {"id": real_id},
    )).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Work order not found")
    same_id = row["driver_id"] is not None and int(row["driver_id"]) == int(driver.id)
    same_name = bool(row["driver_name"]) and row["driver_name"].strip().lower() == (driver.name or "").strip().lower()
    if not (same_id or same_name):
        raise HTTPException(status_code=403, detail="This job is not assigned to you")


@router.get("/driver/jobs")
async def get_driver_jobs(driver_name: Optional[str] = None, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    result = await db.execute(text("""
        SELECT w.id, w.vehicle_id, w.type, w.status, w.priority, w.created_at,
               w.workshop_name, w.total_cost, w.reject_reason,
               v.registration as vehicle_name,
               ws.name AS ws_name, ws.address AS ws_address, ws.phone AS ws_phone,
               ws.latitude AS ws_lat, ws.longitude AS ws_lon
        FROM work_orders w
        LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = w.vehicle_id
        LEFT JOIN business.driver d ON d.id = w.driver_id
        LEFT JOIN workshops ws ON ws.id = w.workshop_id
        WHERE w.driver_id = :driver_id OR LOWER(TRIM(COALESCE(d.name, ''))) = LOWER(TRIM(:driver_name))
        ORDER BY w.created_at DESC
    """), {"driver_id": current_driver.id, "driver_name": current_driver.name or ""})

    rows = result.mappings().all()
    pre_map, _post_map = await _load_inspection_maps(db)
    jobs = []
    for row in rows:
        pre = pre_map.get(row['id'])
        jobs.append({
            "id": f"WO-{row['id']}",           # Display ID for UI
            "job_id": row['id'],               # Integer ID for API calls (use this!)
            "vehicle_name": row['vehicle_name'] or f"Vehicle {row['vehicle_id']}",
            "type": row['type'],
            "status": row['status'],
            "priority": row['priority'],
            "workshop": row['ws_name'] or row['workshop_name'],
            "workshop_address": row['ws_address'] or "",
            "workshop_phone": row['ws_phone'] or "",
            "workshop_latitude": row['ws_lat'],
            "workshop_longitude": row['ws_lon'],
            "cost": row['total_cost'] or 0.0,
            "reject_reason": row['reject_reason'],
            "created_at": row['created_at'].isoformat() if row['created_at'] else "",
            "inspection": {
                "pre": ({
                    "odometer": pre['odometer'] or 0,
                    "issues": pre['issues'] or "",
                } if pre else None)
            },
        })
    return {"jobs": jobs}

@router.post("/driver/jobs/{job_id}/pre-inspection")
async def submit_pre_inspection(job_id: str, payload: PreInspectionPayload, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    await _assert_driver_owns_job(db, real_id, current_driver)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_PENDING], "submit pre-inspection")
    _check_media_sizes(payload.photos)

    # Save inspection with checklist and photos
    await db.execute(text("""
        INSERT INTO inspections (work_order_id, type, odometer, issues, checklist, photos)
        VALUES (:wo_id, 'pre', :odo, :issues, :checklist, :photos)
    """), {
        "wo_id": real_id, "odo": payload.odometer, "issues": payload.issues,
        "checklist": json.dumps(payload.checklist), "photos": json.dumps(payload.photos)
    })

    await db.execute(text("UPDATE work_orders SET status = :s WHERE id = :wo_id"), {"s": ST_TRANSIT, "wo_id": real_id})
    await _log_status(db, real_id, current, ST_TRANSIT, by="driver")
    await db.commit()
    return {"status": "success", "message": "Pre-inspection saved. You are now In Transit."}

@router.post("/driver/jobs/{job_id}/check-in")
async def driver_check_in(job_id: str, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    await _assert_driver_owns_job(db, real_id, current_driver)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_TRANSIT], "check in")
    await db.execute(text("UPDATE work_orders SET status = :s WHERE id = :wo_id"), {"s": ST_PROGRESS, "wo_id": real_id})
    await _log_status(db, real_id, current, ST_PROGRESS, by="driver")
    await db.commit()
    return {"status": "success", "message": "Checked in at workshop."}

@router.post("/driver/jobs/{job_id}/post-inspection")
async def submit_post_inspection(job_id: str, payload: PostInspectionPayload, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_workshop_tables(db)
    real_id = _real_id(job_id)
    await _assert_driver_owns_job(db, real_id, current_driver)
    current = await _get_job_status(db, real_id)
    _require_status(current, [ST_READY], "submit post-inspection")
    _check_media_sizes(payload.photos, payload.signature_url)

    # Validation: Post Odometer >= Pre Odometer
    result = await db.execute(text("""
        SELECT odometer FROM inspections WHERE work_order_id = :wo_id AND type = 'pre' ORDER BY id DESC LIMIT 1
    """), {"wo_id": real_id})
    pre_odo = result.scalar()
    if pre_odo and payload.odometer < pre_odo:
        raise HTTPException(status_code=400, detail="Invalid Odometer! Post-inspection KM cannot be less than Pre-inspection.")

    # Save Post Inspection with checklist, photos, signature
    await db.execute(text("""
        INSERT INTO inspections (work_order_id, type, odometer, pass_status, issues, checklist, photos, signature_url)
        VALUES (:wo_id, 'post', :odo, :pass, :notes, :checklist, :photos, :signature)
    """), {
        "wo_id": real_id, "odo": payload.odometer, "pass": payload.pass_status,
        "notes": payload.notes, "checklist": json.dumps(payload.checklist),
        "photos": json.dumps(payload.photos), "signature": payload.signature_url
    })

    new_status = ST_AWAITING if payload.pass_status else ST_PROGRESS
    msg = "Post-inspection passed. Waiting for Admin approval." if payload.pass_status else "Rejected. Sent back to workshop."

    if payload.pass_status:
        failed_reason = None
        await db.execute(text("UPDATE work_orders SET status = :status WHERE id = :wo_id"),
                         {"status": new_status, "wo_id": real_id})
    else:
        failed_reason = "Driver post-inspection FAILED: " + ((payload.notes or "").strip() or "no notes given")
        await db.execute(text("UPDATE work_orders SET status = :status, reject_reason = :reason WHERE id = :wo_id"),
                         {"status": new_status, "reason": failed_reason, "wo_id": real_id})
    await _log_status(db, real_id, current, new_status, reason=failed_reason, by="driver")
    await db.commit()
    return {"status": "success", "message": msg}

# ==========================================
# ADMIN PORTAL: VEHICLE INSPECTIONS (Pre-Trip / Post-Trip)
# Unified view of TWO sources:
#   - "dvir": new table `dvirs`  (Driver App walk-around inspection)
#   - "insp": old table `inspections` (workshop job pre/post inspections)
# IDs are shown as DVIR-<n> / INS-<n> because both tables count from 1.
# The list endpoint is LIGHT (no signature / photo data). The detail
# endpoint returns the heavy base64 media for ONE record.
# ==========================================
_FAILURE_TOKENS = {"issue", "fail", "failed", "bad", "no", "ng"}


def _safe_json(value, default):
    """Return a parsed JSON value from a JSONB column (dict/list) or a JSON string."""
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return default
    return default


def _is_failure(value) -> bool:
    if value is False:
        return True
    if value is True or value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in _FAILURE_TOKENS
    return False


def _pretty_label(key) -> str:
    return str(key).replace("_", " ").replace("-", " ").strip().title()


def _normalize_checklist(raw) -> list:
    """Return a list of {label, status: 'pass'|'fail', notes} from ANY stored shape.

    Shapes handled:
      - DVIR list:  [{"id": "brakes", "label": "Brakes", "status": "fail", "notes": "..."}]
      - old dict:   {"brakes": "ok", "tyres": "issue"}
      - old dict 2: {"brakes": {"status": "issue", "notes": "..."}}
    """
    raw = _safe_json(raw, [])
    items = []
    if isinstance(raw, list):
        for idx, entry in enumerate(raw):
            if not isinstance(entry, dict):
                continue
            label = entry.get("label") or entry.get("id") or f"Item {idx + 1}"
            items.append({
                "label": str(label),
                "status": "fail" if _is_failure(entry.get("status")) else "pass",
                "notes": entry.get("notes") or "",
            })
    elif isinstance(raw, dict):
        for key, value in raw.items():
            notes = ""
            status_value = value
            if isinstance(value, dict):
                status_value = value.get("status")
                notes = value.get("notes") or ""
            items.append({
                "label": _pretty_label(key),
                "status": "fail" if _is_failure(status_value) else "pass",
                "notes": notes,
            })
    return items


import re

_B64_CHARS = re.compile(r"^[A-Za-z0-9+/=\s]+$")


def _as_image_src(value):
    """Return something a browser can show (data URL or http/https URL), else None.

    Raw base64 WITHOUT the 'data:image/...;base64,' prefix is repaired by sniffing the image type.
    A phone-local path such as file:///... can never be shown, so it returns None.
    """
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    head = s[:12].lower()
    if head.startswith("data:image") or head.startswith("http://") or head.startswith("https://"):
        return s
    if len(s) > 200 and _B64_CHARS.match(s[:400]):
        compact = "".join(s.split())
        for prefix, mime in (("iVBOR", "image/png"), ("/9j/", "image/jpeg"), ("R0lG", "image/gif"),
                             ("UklG", "image/webp"), ("PHN2", "image/svg+xml"), ("PD94", "image/svg+xml")):
            if compact.startswith(prefix):
                return f"data:{mime};base64,{compact}"
    return None


def _usable_image(src) -> bool:
    """True only for images a browser can actually show."""
    return _as_image_src(src) is not None


def _dvir_sql(include_media: bool, single: bool) -> str:
    media = ", d.signature_url AS signature_url, d.odometer_photo AS odometer_photo" if include_media else ""
    where = "WHERE d.id = :rec_id" if single else ""
    limit = "" if single else "LIMIT 500"
    return f"""
        SELECT d.id, d.driver_id, d.vehicle_id, d.type, d.odometer, d.checklist, d.created_at,
               COALESCE(NULLIF(d.vehicle_registration, ''), v.registration) AS vehicle_name,
               dr.name AS driver_name,
               (d.signature_url IS NOT NULL AND d.signature_url <> '') AS has_signature,
               (d.odometer_photo IS NOT NULL AND d.odometer_photo <> '') AS has_odo_photo,
               (SELECT w.id FROM work_orders w WHERE w.dvir_id = d.id ORDER BY w.id LIMIT 1) AS work_order_id
               {media}
        FROM dvirs d
        LEFT JOIN business.driver dr ON dr.id = d.driver_id
        LEFT JOIN business.vehicle_registry v ON v.id = d.vehicle_id
        {where}
        ORDER BY d.created_at DESC
        {limit}
    """


def _insp_sql(include_media: bool, single: bool) -> str:
    media = ", i.signature_url AS signature_url, i.photos AS photos" if include_media else ""
    where = "WHERE i.id = :rec_id" if single else ""
    limit = "" if single else "LIMIT 500"
    return f"""
        SELECT i.id, i.work_order_id, i.type, i.odometer, i.issues, i.pass_status, i.checklist, i.created_at,
               (i.signature_url IS NOT NULL AND i.signature_url <> '') AS has_signature,
               CASE WHEN jsonb_typeof(i.photos) = 'array' THEN jsonb_array_length(i.photos) ELSE 0 END AS photos_count,
               d.name AS driver_name,
               v.registration AS vehicle_name
               {media}
        FROM inspections i
        LEFT JOIN work_orders w ON w.id = i.work_order_id
        LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = w.vehicle_id
        LEFT JOIN business.driver d ON d.id = w.driver_id
        {where}
        ORDER BY i.created_at DESC
        {limit}
    """


def _dvir_row_to_dict(row, include_media: bool) -> dict:
    insp_type = (row["type"] or "").strip().lower()
    type_label = "Pre-Trip" if insp_type == "pre" else ("Post-Trip" if insp_type == "post" else (row["type"] or "Unknown"))
    items = _normalize_checklist(row["checklist"])
    failed_items = [it for it in items if it["status"] == "fail"]
    wo_id = row["work_order_id"]

    data = {
        "id": f"DVIR-{row['id']}",
        "source": "dvir",
        "record_id": row["id"],
        "work_order_id": wo_id,
        "work_order_label": f"WO-{wo_id}" if wo_id else None,
        "driver": row["driver_name"] or "Unassigned",
        "vehicle": row["vehicle_name"] or (f"Vehicle {row['vehicle_id']}" if row["vehicle_id"] else "N/A"),
        "type": type_label,
        "date": row["created_at"].isoformat() if row["created_at"] else None,
        "result": "Failed" if failed_items else "Passed",
        "odometer": row["odometer"] or 0,
        "items_failed": len(failed_items),
        "items_total": len(items),
        "has_signature": bool(row["has_signature"]),
        "photos_count": 1 if row["has_odo_photo"] else 0,
        "issues": ", ".join(it["label"] for it in failed_items),
        "checklist_items": items,
    }
    if include_media:
        odo_photo = _as_image_src(row["odometer_photo"])
        data["signature_url"] = _as_image_src(row["signature_url"])
        data["photos"] = [odo_photo] if odo_photo else []
        # Saved but not viewable (for example a phone-local file:// path): tell the UI so it can explain.
        data["odometer_photo_unusable"] = bool(row["odometer_photo"]) and not odo_photo
        data["signature_unusable"] = bool(row["signature_url"]) and not data["signature_url"]
        data["media_debug"] = {
            "odometer_photo_starts_with": str(row["odometer_photo"] or "")[:30],
            "signature_starts_with": str(row["signature_url"] or "")[:30],
        }
    return data


def _insp_row_to_dict(row, include_media: bool) -> dict:
    insp_type = (row["type"] or "").strip().lower()
    type_label = "Pre-Trip" if insp_type == "pre" else ("Post-Trip" if insp_type == "post" else (row["type"] or "Unknown"))

    # Pre-trip inspections carry no pass/fail flag; a completed one counts as passed.
    if insp_type == "post":
        if row["pass_status"] is True:
            result_label = "Passed"
        elif row["pass_status"] is False:
            result_label = "Failed"
        else:
            result_label = "Pending"
    else:
        result_label = "Passed"

    items = _normalize_checklist(row["checklist"])
    failed = sum(1 for it in items if it["status"] == "fail")
    wo_id = row["work_order_id"]

    data = {
        "id": f"INS-{row['id']}",
        "source": "insp",
        "record_id": row["id"],
        "work_order_id": wo_id,
        "work_order_label": f"WO-{wo_id}" if wo_id else None,
        "driver": row["driver_name"] or "Unassigned",
        "vehicle": row["vehicle_name"] or (f"Vehicle {wo_id}" if wo_id else "N/A"),
        "type": type_label,
        "date": row["created_at"].isoformat() if row["created_at"] else None,
        "result": result_label,
        "odometer": row["odometer"] or 0,
        "items_failed": failed,
        "items_total": len(items),
        "has_signature": bool(row["has_signature"]),
        "photos_count": int(row["photos_count"] or 0),
        "issues": row["issues"] or "",
        "checklist_items": items,
    }
    if include_media:
        raw_photos = _safe_json(row["photos"], [])
        raw_photos = [p for p in raw_photos if isinstance(p, str) and p.strip()] if isinstance(raw_photos, list) else []
        photos = [src for src in (_as_image_src(p) for p in raw_photos) if src]
        data["signature_url"] = _as_image_src(row["signature_url"])
        data["photos"] = photos
        data["photos_unusable"] = len(raw_photos) - len(photos)
        data["signature_unusable"] = bool(row["signature_url"]) and not data["signature_url"]
        data["odometer_photo_unusable"] = False
        data["media_debug"] = {
            "photo_starts_with": [p[:30] for p in raw_photos[:5]],
            "signature_starts_with": str(row["signature_url"] or "")[:30],
        }
    return data


@router.get("/inspections", dependencies=[Depends(require_portal_session)])
async def get_inspections(db: AsyncSession = Depends(get_db)):
    """Admin Portal: unified LIGHT list of DVIRs (new) + inspections (old). No base64 media here."""
    await ensure_workshop_tables(db)
    merged = []

    # 1) New DVIR table. Wrapped so a problem here never hides the old inspections.
    try:
        res = await db.execute(text(_dvir_sql(include_media=False, single=False)))
        for row in res.mappings().all():
            merged.append(_dvir_row_to_dict(row, include_media=False))
    except Exception as e:
        await db.rollback()
        print(f"[inspections] DVIR query failed: {e}")

    # 2) Old inspections table.
    try:
        res = await db.execute(text(_insp_sql(include_media=False, single=False)))
        for row in res.mappings().all():
            merged.append(_insp_row_to_dict(row, include_media=False))
    except Exception as e:
        await db.rollback()
        print(f"[inspections] legacy inspections query failed: {e}")

    sids = get_scoped_device_ids()
    if sids is not None:
        sid_set = set(sids)
        merged = [m for m in merged if m.get("device_id") in sid_set or m.get("vehicle_id") in sid_set]
    merged.sort(key=lambda r: r["date"] or "", reverse=True)
    return {"inspections": merged}


@router.get("/inspections/{source}/{record_id}", dependencies=[Depends(require_portal_session)])
async def get_inspection_detail(source: str, record_id: int, db: AsyncSession = Depends(get_db)):
    """Admin Portal: ONE inspection with signature + photos (heavy base64 data)."""
    await ensure_workshop_tables(db)
    source = (source or "").strip().lower()
    if source == "dvir":
        res = await db.execute(text(_dvir_sql(include_media=True, single=True)), {"rec_id": record_id})
        row = res.mappings().first()
        if not row:
            raise HTTPException(status_code=404, detail="DVIR not found.")
        return {"inspection": _dvir_row_to_dict(row, include_media=True)}
    if source == "insp":
        res = await db.execute(text(_insp_sql(include_media=True, single=True)), {"rec_id": record_id})
        row = res.mappings().first()
        if not row:
            raise HTTPException(status_code=404, detail="Inspection not found.")
        return {"inspection": _insp_row_to_dict(row, include_media=True)}
    raise HTTPException(status_code=400, detail='Invalid source: expected "dvir" or "insp".')

# ==========================================
# DRIVER APP: DVIR / WALK-AROUND INSPECTION (Phase C20)
# ==========================================
class DvirChecklistItem(BaseModel):
    """One row of the walk-around checklist.

    Deliberately loose: `status` is re-validated in the route so a bad/missing value answers with
    a human-readable `detail` string instead of FastAPI's structured 422 error list (the mobile
    client reads `response.data.detail` and shows it to the driver).
    """
    id: Optional[str] = None
    label: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None


class DvirRequest(BaseModel):
    """Body of `POST /api/maintenance/dvir`.

    Every field is Optional on purpose: presence/type checks happen in the route so every failure
    carries a string `detail`. `vehicle_id` is a hint only - the driver is always taken from the
    token, never from this body.
    """
    vehicle_id: Optional[int] = None
    type: Optional[str] = None
    odometer: Optional[float] = None
    odometer_photo: Optional[str] = None
    checklist: Optional[List[DvirChecklistItem]] = None
    signature_url: Optional[str] = None


_VALID_DVIR_TYPES = ("pre", "post")
_VALID_DVIR_STATUSES = ("pass", "fail")


@router.post("/dvir")
async def create_dvir_submission(
    payload: DvirRequest,
    driver=Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
):
    """Persist a driver's walk-around inspection; open a defect work order when it fails.

    Auth: the driver is resolved from the Bearer token (`get_current_driver`), so one driver can
    never file a DVIR as another. Errors always use a string `detail`.

    Signature handling: the client sends a base64 data URL. It is size-capped here (HTTP 413)
    before anything is stored. No server-wide body limit was raised - ~2 MB payloads
    (`MAX_IMAGE_PAYLOAD_CHARS`) fit the default uvicorn/Starlette request handling.

    `odometer_photo` is accepted as-is and is null-tolerant, because the current client build
    sends a local `file:///...` device URI the backend cannot fetch; that must be fixed on the
    client (base64/multipart upload, or a separate upload endpoint returning a URL).
    """
    await ensure_workshop_tables(db)

    # --- type ---------------------------------------------------------------
    inspection_type = (payload.type or "").strip().lower()
    if inspection_type not in _VALID_DVIR_TYPES:
        raise HTTPException(status_code=400, detail='Invalid type: expected "pre" or "post".')

    # --- odometer -----------------------------------------------------------
    if payload.odometer is None:
        raise HTTPException(status_code=400, detail="odometer is required.")
    if payload.odometer < 0:
        raise HTTPException(status_code=400, detail="odometer must be a number >= 0.")

    # --- checklist ----------------------------------------------------------
    if not payload.checklist:
        raise HTTPException(
            status_code=400, detail="checklist is required and must contain at least one item."
        )
    checklist: List[dict] = []
    for index, item in enumerate(payload.checklist):
        status_value = (item.status or "").strip().lower()
        if status_value not in _VALID_DVIR_STATUSES:
            label = item.label or item.id or f"item {index + 1}"
            raise HTTPException(
                status_code=400,
                detail=f'Invalid status for checklist item "{label}": expected "pass" or "fail".',
            )
        checklist.append({
            "id": item.id,
            "label": item.label,
            "status": status_value,
            "notes": item.notes,
        })

    # --- signature ----------------------------------------------------------
    signature = (payload.signature_url or "").strip()
    if not signature:
        raise HTTPException(status_code=400, detail="signature_url is required.")
    if len(signature) > MAX_IMAGE_PAYLOAD_CHARS:
        raise HTTPException(
            status_code=413, detail="signature_url is too large (max ~1.5 MB image)."
        )

    # --- odometer photo size ------------------------------------------------
    if len(payload.odometer_photo or "") > MAX_IMAGE_PAYLOAD_CHARS:
        raise HTTPException(status_code=413, detail="odometer_photo is too large (max ~1.5 MB image).")

    # --- persist ------------------------------------------------------------
    try:
        outcome = await create_dvir(
            db,
            driver_id=driver.id,
            vehicle_id=payload.vehicle_id,
            inspection_type=inspection_type,
            odometer=payload.odometer,
            odometer_photo=payload.odometer_photo,
            checklist=checklist,
            signature_url=signature,
        )
    except DvirError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return {"success": True, **outcome}


@router.get("/driver/safety-score")
async def get_driver_personal_safety_score(driver: dict = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    from app.api.planner import ensure_planner_tables, compute_driver_safety_scores
    await ensure_planner_tables(db)
    dr_id = int(driver.get("id") or 0)
    rows = (await db.execute(text("SELECT * FROM driver_safety_scores WHERE driver_id = :did ORDER BY window_days ASC"), {"did": dr_id})).mappings().all()
    if len(rows) < 2:
        await compute_driver_safety_scores(db, 7)
        await compute_driver_safety_scores(db, 30)
        await db.commit()
        rows = (await db.execute(text("SELECT * FROM driver_safety_scores WHERE driver_id = :did ORDER BY window_days ASC"), {"did": dr_id})).mappings().all()
    by_w = {int(r["window_days"]): dict(r) for r in rows}
    d30 = by_w.get(30) or {"safety_score": 100, "risk_tier": "Elite", "overspeed_count": 0, "hard_braking_count": 0, "hard_accel_count": 0, "hard_cornering_count": 0, "coaching_tip": "Keep up the safe driving!"}
    d7 = by_w.get(7) or d30
    return {
        "driver_id": dr_id,
        "driver_name": driver.get("name"),
        "score_30d": d30.get("safety_score", 100),
        "score_7d": d7.get("safety_score", 100),
        "risk_tier": d30.get("risk_tier", "Elite"),
        "coaching_tip": d30.get("coaching_tip"),
        "events_30d": {
            "overspeed": d30.get("overspeed_count", 0),
            "hard_braking": d30.get("hard_braking_count", 0),
            "hard_acceleration": d30.get("hard_accel_count", 0),
            "hard_cornering": d30.get("hard_cornering_count", 0),
            "accident": d30.get("accident_count", 0),
        },
        "events_7d": {
            "overspeed": d7.get("overspeed_count", 0),
            "hard_braking": d7.get("hard_braking_count", 0),
            "hard_acceleration": d7.get("hard_accel_count", 0),
            "hard_cornering": d7.get("hard_cornering_count", 0),
            "accident": d7.get("accident_count", 0),
        },
    }
