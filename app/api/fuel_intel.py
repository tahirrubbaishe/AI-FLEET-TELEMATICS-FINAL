from app.core.module_guard import require_module
import asyncio, json, math, re
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.db import get_db
router = APIRouter(prefix="/api/fuel-intel", tags=list(("FuelIntel",)), dependencies=list((Depends(require_portal_session),)))
_ready, _lock = False, asyncio.Lock()
async def ensure_fuel_tables(db: AsyncSession):
    global _ready
    if _ready: return
    async with _lock:
        if _ready: return
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.fuel_receipts (id SERIAL PRIMARY KEY, device_id INT, vehicle_name VARCHAR(120) NOT NULL, liters NUMERIC(10,2) NOT NULL, unit_price NUMERIC(10,2) NOT NULL DEFAULT 272.89, total_cost NUMERIC(12,2) NOT NULL, odometer_km DOUBLE PRECISION DEFAULT 0, station VARCHAR(120) DEFAULT '', filled_at TIMESTAMP DEFAULT NOW())"))
        await db.commit(); _ready = True
def _extract_fuel(attr_str: str) -> Optional[float]:
    if not attr_str: return None
    m = re.search(r"\"(?:fuel|fuelLevel|io87|adc1)\"\s*:\s*([0-9]+(?:\.[0-9]+)?)", attr_str)
    return float(m.group(1)) if m else None
def _pt_in_poly(lat: float, lng: float, poly: list) -> bool:
    inside, n = False, len(poly)
    if n < 3: return False
    j = n - 1
    for i in range(n):
        yi, xi, yj, xj = poly[i].__getitem__(0), poly[i].__getitem__(1), poly[j].__getitem__(0), poly[j].__getitem__(1)
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi): inside = not inside
        j = i
    return inside
@router.get("/overview", dependencies=[Depends(require_module("analytics"))])
async def get_fuel_intelligence(fuel_price: float = Query(272.89), db: AsyncSession = Depends(get_db)):
    await ensure_fuel_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"kpis": {"suspicious_thefts": 0, "total_drops": 0, "idle_wasted_l": 0.0, "avg_cost_per_km": 0.0}, "thefts": [], "idlers": [], "cost_per_km": [], "receipts": []}
    hubs = list()
    try:
        for r in (await db.execute(text("SELECT name, coordinates_json FROM business.fleet_polygons WHERE active = TRUE"))).mappings().all():
            hubs.append((r["name"], json.loads(r["coordinates_json"] or "[]")))
    except Exception: pass
    pos_sql = text("SELECT p.deviceid, d.name AS vname, p.latitude, p.longitude, p.speed, p.devicetime, p.attributes FROM public.tc_positions p JOIN public.tc_devices d ON d.id = p.deviceid WHERE p.devicetime >= NOW() - INTERVAL '48 hours' AND (p.attributes LIKE '%fuel%' OR p.attributes LIKE '%io87%' OR p.attributes LIKE '%adc1%') ORDER BY p.deviceid, p.devicetime ASC LIMIT 4000")
    by_dev, thefts = {}, list()
    for r in (await db.execute(text(pos_sql.text.replace("WHERE ", "WHERE p.deviceid = ANY(:sids) AND ")) if sids is not None else pos_sql, {"sids": sids} if sids is not None else {})).mappings().all():
        fv = _extract_fuel(r.get("attributes") or "")
        if fv is None: continue
        by_dev.setdefault(r["deviceid"], list()).append((r["vname"], r["latitude"], r["longitude"], float(r["speed"] or 0)*1.852, r["devicetime"], fv))
    for did, pts in by_dev.items():
        for idx in range(1, len(pts)):
            vname, lat, lng, spd, ts, fv = pts[idx]
            _, _, _, _, pts_prev, fv_prev = pts[idx - 1]
            drop = round(fv_prev - fv, 1)
            mins = (ts - pts_prev).total_seconds() / 60.0 if (ts and pts_prev) else 999
            if drop >= 10.0 and mins <= 30.0 and spd < 5.0:
                matched_hub = next((hn for hn, coords in hubs if lat and lng and _pt_in_poly(lat, lng, coords)), None)
                thefts.append({"device_id": did, "vehicle_name": vname, "drop_val": drop, "before": fv_prev, "after": fv, "mins": round(mins, 1), "lat": lat, "lng": lng, "zone": matched_hub or "Unapproved Roadside", "suspicious": matched_hub is None, "time": str(ts)[:16]})
    idle_sql = text(r'''SELECT d.id AS device_id, d.name AS vehicle_name, COUNT(*) * 2 AS idle_mins, ROUND(CAST(COUNT(*) * 2 * 0.035 AS numeric), 2) AS wasted_liters FROM public.tc_positions p JOIN public.tc_devices d ON d.id = p.deviceid WHERE p.devicetime >= NOW() - INTERVAL '24 hours' AND COALESCE(p.speed,0) = 0 AND p.attributes LIKE '%"ignition"\:true%' GROUP BY d.id, d.name HAVING COUNT(*) >= 10 ORDER BY idle_mins DESC LIMIT 20''')
    idlers = [dict(r) for r in (await db.execute(text(idle_sql.text.replace("WHERE ", "WHERE d.id = ANY(:sids) AND ")) if sids is not None else idle_sql, {"sids": sids} if sids is not None else {})).mappings().all()]
    for x in idlers: x["wasted_liters"] = float(x["wasted_liters"] or 0); x["idle_cost"] = round(x["wasted_liters"] * fuel_price, 0)
    cpk_sql = text(r'''SELECT d.id AS device_id, d.name AS vehicle_name, ROUND(CAST(GREATEST(COALESCE(CAST((regexp_match(COALESCE(p.attributes, ''), '"distance"\s*\:\s*(-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?)'))[1] AS numeric), 0)/1000.0, 25) AS numeric), 1) AS est_km, COALESCE((SELECT SUM(total_cost) FROM work_orders w WHERE w.vehicle_id = d.id), 0) AS maint_cost, COALESCE((SELECT SUM(amount) FROM business.mtag_transactions m WHERE m.device_id = d.id), 0) AS toll_cost, COALESCE((SELECT SUM(fine_amount) FROM business.echallans c WHERE c.device_id = d.id), 0) AS fine_cost, COALESCE((SELECT SUM(total_cost) FROM business.fuel_receipts f WHERE f.device_id = d.id), 0) AS fuel_cost FROM public.tc_devices d LEFT JOIN public.tc_positions p ON p.id = d.positionid WHERE d.disabled = FALSE ORDER BY d.lastupdate DESC NULLS LAST LIMIT 25''')
    cpk_rows = list()
    for r in (await db.execute(text(cpk_sql.text.replace("WHERE d.disabled = FALSE", "WHERE d.disabled = FALSE AND d.id = ANY(:sids)")) if sids is not None else cpk_sql, {"sids": sids} if sids is not None else {})).mappings().all():
        item = dict(r)
        for k in ("est_km", "maint_cost", "toll_cost", "fine_cost", "fuel_cost"): item[k] = float(item.get(k) or 0)
        if item["fuel_cost"] == 0: item["fuel_cost"] = round((item["est_km"] * 0.14) * fuel_price, 0)
        tot = item["fuel_cost"] + item["maint_cost"] + item["toll_cost"] + item["fine_cost"]
        item["total_cost"] = round(tot, 0)
        item["cost_per_km"] = round(tot / max(item["est_km"], 1.0), 2)
        cpk_rows.append(item)
    cpk_rows.sort(key=lambda x: x["cost_per_km"], reverse=True)
    receipts = [dict(r) for r in (await db.execute(text("SELECT * FROM business.fuel_receipts WHERE device_id = ANY(:sids) ORDER BY filled_at DESC LIMIT 30") if sids is not None else text("SELECT * FROM business.fuel_receipts ORDER BY filled_at DESC LIMIT 30"), {"sids": sids} if sids is not None else {})).mappings().all()]
    for rc in receipts: rc["liters"] = float(rc["liters"]); rc["unit_price"] = float(rc["unit_price"]); rc["total_cost"] = float(rc["total_cost"])
    susp_cnt = sum(1 for t in thefts if t["suspicious"])
    avg_cpk = round(sum(x["cost_per_km"] for x in cpk_rows) / max(len(cpk_rows), 1), 2)
    return {"kpis": {"suspicious_thefts": susp_cnt, "total_drops": len(thefts), "idle_wasted_l": round(sum(x["wasted_liters"] for x in idlers), 1), "avg_cost_per_km": avg_cpk}, "thefts": thefts, "idlers": idlers, "cost_per_km": cpk_rows, "receipts": receipts}
class FuelReceiptIn(BaseModel):
    device_id: Optional[int] = None; vehicle_name: str; liters: float; unit_price: float = 272.89; odometer_km: float = 0; station: Optional[str] = ""
@router.post("/receipts")
async def create_fuel_receipt(payload: FuelReceiptIn, db: AsyncSession = Depends(get_db)):
    await ensure_fuel_tables(db)
    tot = round(payload.liters * payload.unit_price, 2)
    rid = (await db.execute(text("INSERT INTO business.fuel_receipts (device_id, vehicle_name, liters, unit_price, total_cost, odometer_km, station) VALUES (:did,:vn,:lit,:up,:tot,:odo,:st) RETURNING id"), {"did": payload.device_id, "vn": payload.vehicle_name.strip(), "lit": payload.liters, "up": payload.unit_price, "tot": tot, "odo": payload.odometer_km, "st": payload.station or ""})).scalar_one()
    await db.commit(); return {"id": rid, "total_cost": tot}
