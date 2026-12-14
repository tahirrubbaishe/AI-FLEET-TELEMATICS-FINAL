import asyncio, json, math
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.db import get_db
router = APIRouter(prefix="/api/geofence-eta", tags=list(("GeofenceETA",)), dependencies=list((Depends(require_portal_session),)))
_ready, _lock, PKT = False, asyncio.Lock(), timezone(timedelta(hours=5))
async def ensure_tables(db: AsyncSession):
    global _ready
    if _ready: return
    async with _lock:
        if _ready: return
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.fleet_polygons (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, zone_type VARCHAR(40) DEFAULT 'Hub', color VARCHAR(20) DEFAULT '#2563eb', coordinates_json TEXT NOT NULL, centroid_lat DOUBLE PRECISION NOT NULL, centroid_lng DOUBLE PRECISION NOT NULL, area_sq_km DOUBLE PRECISION DEFAULT 0, max_dwell_mins INT DEFAULT 60, speed_limit_kmh INT DEFAULT 80, active BOOLEAN DEFAULT TRUE, notes TEXT, created_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.polygon_eta_trips (id SERIAL PRIMARY KEY, device_id INT NOT NULL, vehicle_name VARCHAR(120) NOT NULL, origin_polygon_id INT, waypoint_polygon_id INT, dest_polygon_id INT NOT NULL, target_speed_kmh DOUBLE PRECISION DEFAULT 50, planned_arrival TIMESTAMP, status VARCHAR(30) DEFAULT 'Active', last_inside BOOLEAN DEFAULT FALSE, waypoint_cleared BOOLEAN DEFAULT FALSE, dwell_alerted BOOLEAN DEFAULT FALSE, entered_at TIMESTAMP, exited_at TIMESTAMP, notes TEXT, created_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("ALTER TABLE business.polygon_eta_trips ADD COLUMN IF NOT EXISTS waypoint_polygon_id INT, ADD COLUMN IF NOT EXISTS waypoint_cleared BOOLEAN DEFAULT FALSE, ADD COLUMN IF NOT EXISTS dwell_alerted BOOLEAN DEFAULT FALSE"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.polygon_events (id SERIAL PRIMARY KEY, device_id INT NOT NULL, vehicle_name VARCHAR(120) NOT NULL, polygon_id INT NOT NULL, polygon_name VARCHAR(120) NOT NULL, event_type VARCHAR(30) NOT NULL, lat DOUBLE PRECISION, lng DOUBLE PRECISION, speed_kmh DOUBLE PRECISION, event_time TIMESTAMP DEFAULT NOW())"))
        await db.commit(); _ready = True
def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
def point_in_poly(lat: float, lng: float, poly: list) -> bool:
    inside, n = False, len(poly)
    if n < 3: return False
    j = n - 1
    for i in range(n):
        yi, xi, yj, xj = poly[i][0], poly[i][1], poly[j][0], poly[j][1]
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi): inside = not inside
        j = i
    return inside
def poly_stats(coords: list):
    n = len(coords)
    clat, clng, area = sum(c[0] for c in coords) / n, sum(c[1] for c in coords) / n, 0.0
    for i in range(n):
        j = (i + 1) % n
        x1, y1 = coords[i][1] * 111.32 * math.cos(math.radians(clat)), coords[i][0] * 110.57
        x2, y2 = coords[j][1] * 111.32 * math.cos(math.radians(clat)), coords[j][0] * 110.57
        area += x1 * y2 - x2 * y1
    return clat, clng, round(abs(area) / 2.0, 3)
class PolygonIn(BaseModel):
    name: str; zone_type: str = "Hub"; color: str = "#2563eb"; coordinates: list; max_dwell_mins: int = 60; speed_limit_kmh: int = 80; notes: Optional[str] = ""
class EtaTripIn(BaseModel):
    device_id: int; waypoint_polygon_id: Optional[int] = None; dest_polygon_id: int; target_speed_kmh: float = 55.0; planned_arrival: Optional[str] = None; notes: Optional[str] = ""
@router.get("/vehicles")
async def search_vehicles(q: str = Query(""), db: AsyncSession = Depends(get_db)):
    await ensure_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return []
    sql = text("SELECT d.id, d.name, d.uniqueid, d.status, p.latitude, p.longitude, ROUND((COALESCE(p.speed,0)*1.852)::numeric,1) AS speed_kmh, p.address FROM public.tc_devices d LEFT JOIN public.tc_positions p ON p.id = d.positionid WHERE d.disabled = FALSE AND (:sids_null OR d.id = ANY(:sids)) AND (:q = '%%' OR d.name ILIKE :q OR d.uniqueid ILIKE :q) ORDER BY d.lastupdate DESC NULLS LAST LIMIT 40")
    return list(dict(r) for r in (await db.execute(sql, {"q": f"%{q.strip()}%", "sids_null": sids is None, "sids": sids or []})).mappings().all())
@router.get("/polygons")
async def list_polygons(db: AsyncSession = Depends(get_db)):
    await ensure_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return []
    rows = (await db.execute(text("SELECT * FROM business.fleet_polygons WHERE active = TRUE ORDER BY id DESC"))).mappings().all()
    return list({**dict(r), "coordinates": json.loads(r.get("coordinates_json") or "[]")} for r in rows)
@router.post("/polygons")
async def create_polygon(payload: PolygonIn, db: AsyncSession = Depends(get_db)):
    await ensure_tables(db)
    if len(payload.coordinates) < 3: raise HTTPException(400, "Need at least 3 points")
    clat, clng, area = poly_stats(payload.coordinates)
    pid = (await db.execute(text("INSERT INTO business.fleet_polygons (name, zone_type, color, coordinates_json, centroid_lat, centroid_lng, area_sq_km, max_dwell_mins, speed_limit_kmh, notes) VALUES (:name,:zt,:col,:cjs,:clat,:clng,:area,:md,:sl,:notes) RETURNING id"), {"name": payload.name.strip(), "zt": payload.zone_type, "col": payload.color, "cjs": json.dumps(payload.coordinates), "clat": clat, "clng": clng, "area": area, "md": payload.max_dwell_mins, "sl": payload.speed_limit_kmh, "notes": payload.notes or ""})).scalar_one()
    await db.commit(); return {"id": pid, "centroid_lat": clat, "centroid_lng": clng, "area_sq_km": area}
@router.delete("/polygons/{poly_id}")
async def delete_polygon(poly_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_tables(db); await db.execute(text("UPDATE business.fleet_polygons SET active = FALSE WHERE id = :pid"), {"pid": poly_id}); await db.commit(); return {"deleted": poly_id}
@router.get("/events")
async def list_polygon_events(db: AsyncSession = Depends(get_db)):
    await ensure_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return []
    if sids is not None: return list(dict(r) for r in (await db.execute(text("SELECT * FROM business.polygon_events WHERE device_id = ANY(:sids) ORDER BY event_time DESC LIMIT 100"), {"sids": sids})).mappings().all())
    return list(dict(r) for r in (await db.execute(text("SELECT * FROM business.polygon_events ORDER BY event_time DESC LIMIT 100"))).mappings().all())
@router.get("/trips")
async def list_live_eta_trips(db: AsyncSession = Depends(get_db)):
    await ensure_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"kpis": {"active_trips": 0, "inside_zone": 0, "alerts": 0, "total_polygons": 0}, "trips": []}
    polys = {r["id"]: {**dict(r), "coords": json.loads(r["coordinates_json"])} for r in (await db.execute(text("SELECT * FROM business.fleet_polygons WHERE active = TRUE"))).mappings().all()}
    trips = (await db.execute(text("SELECT * FROM business.polygon_eta_trips WHERE (:sids_null OR device_id = ANY(:sids)) ORDER BY id DESC LIMIT 200"), {"sids_null": sids is None, "sids": sids or []})).mappings().all()
    if not trips: return {"kpis": {"active_trips": 0, "inside_zone": 0, "alerts": 0, "total_polygons": len(polys)}, "trips": list()}
    dids = list({t["device_id"] for t in trips})
    pos_map = {r["id"]: dict(r) for r in (await db.execute(text("SELECT d.id, d.name, d.status, p.latitude, p.longitude, COALESCE(p.speed,0)*1.852 AS speed_kmh, p.address FROM public.tc_devices d LEFT JOIN public.tc_positions p ON p.id = d.positionid WHERE d.id = ANY(:ids)"), {"ids": dids})).mappings().all()}
    now_pkt, results, inside_cnt, alert_cnt = datetime.now(PKT).replace(tzinfo=None), list(), 0, 0
    for t in trips:
        dest, wp, dev = polys.get(t["dest_polygon_id"]), polys.get(t.get("waypoint_polygon_id")), pos_map.get(t["device_id"], {})
        lat, lng, spd = dev.get("latitude"), dev.get("longitude"), float(dev.get("speed_kmh") or 0.0)
        wp_cleared = bool(t.get("waypoint_cleared")) or (wp is None)
        if wp and not wp_cleared and lat is not None and lng is not None and point_in_poly(lat, lng, wp["coords"]):
            wp_cleared = True
            await db.execute(text("INSERT INTO business.polygon_events (device_id, vehicle_name, polygon_id, polygon_name, event_type, lat, lng, speed_kmh) VALUES (:did,:vn,:pid,:pn,'WAYPOINT_CLEARED',:lat,:lng,:spd)"), {"did": t["device_id"], "vn": t["vehicle_name"], "pid": wp["id"], "pn": wp["name"], "lat": lat, "lng": lng, "spd": round(spd, 1)})
            await db.execute(text("UPDATE business.polygon_eta_trips SET waypoint_cleared = TRUE WHERE id = :tid"), {"tid": t["id"]})
        inside = bool(dest and lat is not None and lng is not None and point_in_poly(lat, lng, dest["coords"]))
        leg1_km = haversine_km(lat, lng, wp["centroid_lat"], wp["centroid_lng"]) if (wp and not wp_cleared and lat is not None) else 0.0
        leg2_km = haversine_km(wp["centroid_lat"], wp["centroid_lng"], dest["centroid_lat"], dest["centroid_lng"]) if (wp and not wp_cleared and dest) else (haversine_km(lat, lng, dest["centroid_lat"], dest["centroid_lng"]) if (dest and lat is not None) else 0.0)
        dist_km = round(leg1_km + leg2_km, 2) if (dest and lat is not None) else None
        eff_spd = spd if spd >= 12.0 else float(t["target_speed_kmh"] or 50.0)
        eta_mins = 0 if inside else (max(1, round((dist_km * 1.22 / max(eff_spd, 15.0)) * 60)) if dist_km is not None else None)
        eta_clock = (now_pkt + timedelta(minutes=eta_mins)).strftime("%H:%M") if eta_mins is not None else "--"
        if inside != bool(t["last_inside"]) and dest:
            ev = "BREACH_ALERT" if (inside and dest["zone_type"] == "Restricted Zone") else ("ENTERED_POLYGON" if inside else "EXITED_POLYGON")
            await db.execute(text("INSERT INTO business.polygon_events (device_id, vehicle_name, polygon_id, polygon_name, event_type, lat, lng, speed_kmh) VALUES (:did,:vn,:pid,:pn,:et,:lat,:lng,:spd)"), {"did": t["device_id"], "vn": t["vehicle_name"], "pid": dest["id"], "pn": dest["name"], "et": ev, "lat": lat, "lng": lng, "spd": round(spd, 1)})
            await db.execute(text("UPDATE business.polygon_eta_trips SET last_inside=:ins, dwell_alerted=FALSE, entered_at=CASE WHEN :ins THEN NOW() ELSE entered_at END, exited_at=CASE WHEN NOT :ins THEN NOW() ELSE exited_at END, status=CASE WHEN :ins THEN 'Arrived' ELSE 'Active' END WHERE id=:tid"), {"ins": inside, "tid": t["id"]})
        dwell_mins = int((now_pkt - t["entered_at"]).total_seconds() // 60) if (inside and t["entered_at"]) else 0
        max_dwell = int(dest["max_dwell_mins"] or 60) if dest else 60
        over_dwell = bool(inside and dwell_mins > max_dwell)
        if over_dwell and not bool(t.get("dwell_alerted")) and dest:
            await db.execute(text("INSERT INTO business.polygon_events (device_id, vehicle_name, polygon_id, polygon_name, event_type, lat, lng, speed_kmh) VALUES (:did,:vn,:pid,:pn,'OVER_DWELL_ALERT',:lat,:lng,:spd)"), {"did": t["device_id"], "vn": t["vehicle_name"], "pid": dest["id"], "pn": dest["name"], "lat": lat, "lng": lng, "spd": round(spd, 1)})
            await db.execute(text("UPDATE business.polygon_eta_trips SET dwell_alerted = TRUE WHERE id = :tid"), {"tid": t["id"]})
        breach = bool(inside and dest and dest["zone_type"] == "Restricted Zone")
        risk = "Breach!" if breach else ("Dwell Exceeded" if over_dwell else ("Arrived" if inside else "On-Time"))
        if inside: inside_cnt += 1
        if breach or over_dwell: alert_cnt += 1
        results.append({**dict(t), "dest_name": dest["name"] if dest else "Deleted Zone", "dest_color": dest["color"] if dest else "#64748b", "dest_lat": dest["centroid_lat"] if dest else None, "dest_lng": dest["centroid_lng"] if dest else None, "wp_name": wp["name"] if wp else None, "wp_lat": wp["centroid_lat"] if wp else None, "wp_lng": wp["centroid_lng"] if wp else None, "wp_cleared": wp_cleared, "lat": lat, "lng": lng, "speed_kmh": round(spd, 1), "inside_zone": inside, "distance_km": dist_km, "eta_mins": eta_mins, "eta_clock": eta_clock, "dwell_mins": dwell_mins, "max_dwell_mins": max_dwell, "risk": risk})
    await db.commit()
    return {"kpis": {"active_trips": len(results), "inside_zone": inside_cnt, "alerts": alert_cnt, "total_polygons": len(polys)}, "trips": results}
@router.post("/trips")
async def create_eta_trip(payload: EtaTripIn, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (payload.get('device_id') or payload.get('traccar_device_id')) if isinstance(payload, dict) else (getattr(payload, 'device_id', None) or getattr(payload, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_tables(db)
    vname = (await db.execute(text("SELECT name FROM public.tc_devices WHERE id = :did"), {"did": payload.device_id})).scalar_one_or_none()
    if not vname: raise HTTPException(404, "Vehicle not found")
    tid = (await db.execute(text("INSERT INTO business.polygon_eta_trips (device_id, vehicle_name, waypoint_polygon_id, dest_polygon_id, target_speed_kmh, notes) VALUES (:did,:vn,:wid,:pid,:spd,:notes) RETURNING id"), {"did": payload.device_id, "vn": vname, "wid": payload.waypoint_polygon_id, "pid": payload.dest_polygon_id, "spd": payload.target_speed_kmh, "notes": payload.notes or ""})).scalar_one()
    await db.commit(); return {"id": tid, "vehicle_name": vname}
@router.delete("/trips/{trip_id}")
async def delete_eta_trip(trip_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_tables(db); await db.execute(text("DELETE FROM business.polygon_eta_trips WHERE id = :tid"), {"tid": trip_id}); await db.commit(); return {"deleted": trip_id}

import httpx
_osrm_cache = {}
@router.get("/route")
async def get_road_route(coords: str = Query(...)):
    if coords in _osrm_cache: return _osrm_cache.get(coords)
    url = f"https://project-osrm.org{coords}?overview=full&geometries=geojson"
    async with httpx.AsyncClient(timeout=15.0) as cl:
        r = await cl.get(url)
        d = r.json()
    routes = d.get("routes") or list()
    if not routes: return {"points": list(), "distance_km": 0, "duration_mins": 0}
    rt = routes.pop(0)
    raw = rt.get("geometry", {}).get("coordinates") or list()
    pts = list(list((c.pop(1), c.pop(0))) for c in raw if len(c) >= 2)
    out = {"points": pts, "distance_km": round(rt.get("distance", 0) / 1000.0, 2), "duration_mins": round(rt.get("duration", 0) / 60.0)}
    _osrm_cache.setdefault(coords, out)
    return out
