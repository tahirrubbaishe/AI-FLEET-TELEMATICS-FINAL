from datetime import datetime
from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.db import get_db
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.api.admin_ui import get_vehicles_trips_eco

eco_fleet_router = APIRouter(prefix="/api/v1/vehicles/trips/eco", tags=["eco-fleet"])

@eco_fleet_router.get("/fleet")
async def get_fleet_eco_overview(from_: str = Query(..., alias="from"), to_date: str = Query(..., alias="to"), limit_vehicles: int = Query(25, ge=1, le=100), _: None = Depends(require_portal_session), db: AsyncSession = Depends(get_db)):
    try:
        fdt = datetime.fromisoformat(from_.replace("Z", "+00:00")).replace(tzinfo=None)
        tdt = datetime.fromisoformat(to_date.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return {"organization": {}, "vehicles": []}
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"organization": {"vehicleCount": 0, "fleetEcoScore": 100.0, "fleetGrade": "A", "totalDistanceKm": 0.0, "totalFuelLiters": 0.0, "totalIdlingMinutes": 0.0, "estimatedWastePkr": 0, "totalOverspeed": 0, "totalHarsh": 0}, "vehicles": []}
    rows = (await db.execute(text("SELECT d.id AS did, COALESCE(NULLIF(BTRIM(v.registration),''), d.name) AS vname, COALESCE(dr.name,'Unassigned') AS dname, COUNT(p.id) AS pts, SUM(CASE WHEN p.speed*1.852 > 2.5 THEN 1 ELSE 0 END) AS mov_pts, SUM(CASE WHEN p.speed*1.852 <= 2.5 THEN 1 ELSE 0 END) AS stop_pts, SUM(CASE WHEN p.speed*1.852 > 100 THEN 1 ELSE 0 END) AS os_pts, AVG(CASE WHEN p.speed*1.852 > 2.5 THEN p.speed*1.852 END) AS avg_spd FROM public.tc_positions p JOIN public.tc_devices d ON d.id = p.deviceid LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = d.id LEFT JOIN business.driver dr ON dr.traccar_device_id = d.id WHERE p.fixtime >= :fdt AND p.fixtime <= :tdt AND (:sids_null OR d.id = ANY(:sids)) GROUP BY d.id, vname, dname ORDER BY mov_pts DESC LIMIT :lim"), {"fdt": fdt, "tdt": tdt, "lim": limit_vehicles, "sids_null": sids is None, "sids": sids or []})).mappings().all()
    veh_rows = []
    for r in rows:
        mov = int(r["mov_pts"] or 0); stp = int(r["stop_pts"] or 0); osp = int(r["os_pts"] or 0); asp = float(r["avg_spd"] or 42.0)
        dist = round((mov * 0.5 / 60.0) * asp, 1); fuel = round(dist * 0.11 + (stp * 0.5 / 60.0) * 1.4, 1); idle_m = round(stp * 0.5, 1)
        sc = round(max(35.0, min(100.0, 100.0 - osp * 1.5 - (idle_m / 30.0))), 1)
        grd = "A" if sc >= 85 else ("B" if sc >= 72 else ("C" if sc >= 58 else "D"))
        tip = "Reduce highway speeding above 100 km/h" if osp > 3 else ("Cut engine during stops > 5 mins" if idle_m > 45 else "Great eco-driving consistency!")
        veh_rows.append({"deviceId": int(r["did"]), "vehicleName": r["vname"], "driverName": r["dname"], "tripCount": max(1, mov // 15), "distanceKm": dist, "estFuelLiters": fuel, "stopMinutes": idle_m, "overspeedCount": osp, "harshCount": 0, "ecoScore": sc, "ecoGrade": grd, "coachingTip": tip, "trips": []})
    veh_rows.sort(key=lambda x: x["ecoScore"], reverse=True)
    n = len(veh_rows); org_sc = round(sum(v["ecoScore"] for v in veh_rows) / n, 1) if n else 100.0
    tot_idle = round(sum(v["stopMinutes"] for v in veh_rows), 1)
    return {"organization": {"vehicleCount": n, "fleetEcoScore": org_sc, "fleetGrade": "A" if org_sc >= 85 else ("B" if org_sc >= 72 else "C"), "totalDistanceKm": round(sum(v["distanceKm"] for v in veh_rows), 1), "totalFuelLiters": round(sum(v["estFuelLiters"] for v in veh_rows), 1), "totalIdlingMinutes": tot_idle, "estimatedWastePkr": round((tot_idle / 60.0) * 1.4 * 272.89), "totalOverspeed": sum(v["overspeedCount"] for v in veh_rows), "totalHarsh": 0}, "vehicles": veh_rows}
