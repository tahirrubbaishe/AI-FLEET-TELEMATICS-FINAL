import asyncio, math, secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.admin_ui import require_portal_session
from app.db import get_db
admin_router = APIRouter(prefix="/api/share-links", tags=list(("ShareLinks",)), dependencies=list((Depends(require_portal_session),)))
public_router = APIRouter(tags=list(("PublicTracking",)))
_ready, _lock, PKT = False, asyncio.Lock(), timezone(timedelta(hours=5))
async def ensure_share_tables(db: AsyncSession):
    global _ready
    if _ready: return
    async with _lock:
        if _ready: return
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.customer_share_links (id SERIAL PRIMARY KEY, token VARCHAR(64) UNIQUE NOT NULL, trip_id INT, device_id INT NOT NULL, vehicle_name VARCHAR(120) NOT NULL, customer_name VARCHAR(120) DEFAULT '', shipment_ref VARCHAR(80) DEFAULT '', dest_name VARCHAR(120) DEFAULT '', dest_lat DOUBLE PRECISION, dest_lng DOUBLE PRECISION, expires_at TIMESTAMP NOT NULL, revoked BOOLEAN DEFAULT FALSE, view_count INT DEFAULT 0, created_at TIMESTAMP DEFAULT NOW())"))
        await db.commit(); _ready = True
class ShareLinkIn(BaseModel):
    trip_id: Optional[int] = None; device_id: int; vehicle_name: str; customer_name: Optional[str] = ""; shipment_ref: Optional[str] = ""; dest_name: Optional[str] = ""; dest_lat: Optional[float] = None; dest_lng: Optional[float] = None; hours_valid: int = 24
@admin_router.get("")
async def list_share_links(db: AsyncSession = Depends(get_db)):
    await ensure_share_tables(db)
    now_pkt = datetime.now(PKT).replace(tzinfo=None)
    rows = (await db.execute(text("SELECT * FROM business.customer_share_links WHERE revoked = FALSE ORDER BY id DESC LIMIT 60"))).mappings().all()
    out = list()
    for r in rows:
        d = dict(r); d["expired"] = bool(d["expires_at"] and d["expires_at"] < now_pkt); out.append(d)
    return out
@admin_router.post("")
async def create_share_link(payload: ShareLinkIn, db: AsyncSession = Depends(get_db)):
    await ensure_share_tables(db)
    tok = secrets.token_urlsafe(18)
    exp = datetime.now(PKT).replace(tzinfo=None) + timedelta(hours=max(1, min(payload.hours_valid, 720)))
    lid = (await db.execute(text("INSERT INTO business.customer_share_links (token, trip_id, device_id, vehicle_name, customer_name, shipment_ref, dest_name, dest_lat, dest_lng, expires_at) VALUES (:tk,:tid,:did,:vn,:cn,:sr,:dn,:dlat,:dlng,:exp) RETURNING id"), {"tk": tok, "tid": payload.trip_id, "did": payload.device_id, "vn": payload.vehicle_name, "cn": payload.customer_name or "", "sr": payload.shipment_ref or "", "dn": payload.dest_name or "", "dlat": payload.dest_lat, "dlng": payload.dest_lng, "exp": exp})).scalar_one()
    await db.commit(); return {"id": lid, "token": tok, "expires_at": exp.isoformat()}
@admin_router.delete("/{link_id}")
async def revoke_share_link(link_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_share_tables(db); await db.execute(text("UPDATE business.customer_share_links SET revoked = TRUE WHERE id = :id"), {"id": link_id}); await db.commit(); return {"revoked": link_id}
def _hav(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
@public_router.get("/api/public/track/{token}")
async def public_track_data(token: str, db: AsyncSession = Depends(get_db)):
    await ensure_share_tables(db)
    lnk = (await db.execute(text("SELECT * FROM business.customer_share_links WHERE token = :tk"), {"tk": token})).mappings().first()
    if not lnk or lnk["revoked"]: raise HTTPException(404, "Tracking link is invalid or revoked.")
    now_pkt = datetime.now(PKT).replace(tzinfo=None)
    if lnk["expires_at"] and lnk["expires_at"] < now_pkt: raise HTTPException(410, "This tracking link has expired.")
    await db.execute(text("UPDATE business.customer_share_links SET view_count = COALESCE(view_count,0) + 1 WHERE id = :id"), {"id": lnk["id"]})
    pos = (await db.execute(text("SELECT d.name, d.status, p.latitude, p.longitude, COALESCE(p.speed,0)*1.852 AS speed_kmh, p.address, p.devicetime FROM public.tc_devices d LEFT JOIN public.tc_positions p ON p.id = d.positionid WHERE d.id = :did"), {"did": lnk["device_id"]})).mappings().first()
    await db.commit()
    lat, lng, spd = (pos["latitude"] if pos else None), (pos["longitude"] if pos else None), float((pos["speed_kmh"] if pos else 0) or 0)
    dlat, dlng = lnk.get("dest_lat"), lnk.get("dest_lng")
    dist = round(_hav(lat, lng, dlat, dlng), 2) if (lat is not None and dlat is not None) else None
    eta_m = max(1, round((dist * 1.22 / max(spd if spd >= 12 else 55.0, 15.0)) * 60)) if dist is not None else None
    eta_clk = (now_pkt + timedelta(minutes=eta_m)).strftime("%H:%M PKT") if eta_m is not None else "--"
    return {"vehicle_name": lnk["vehicle_name"], "customer_name": lnk["customer_name"], "shipment_ref": lnk["shipment_ref"], "dest_name": lnk["dest_name"], "dest_lat": dlat, "dest_lng": dlng, "lat": lat, "lng": lng, "speed_kmh": round(spd, 1), "status": (pos["status"] if pos else "offline"), "address": (pos["address"] if pos else ""), "distance_km": dist, "eta_mins": eta_m, "eta_clock": eta_clk, "expires_at": str(lnk["expires_at"])[:16]}

@public_router.get("/track/{token}", response_class=HTMLResponse)
async def public_track_page(token: str):
    return '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Live Shipment Tracking</title><link rel="stylesheet" href="https://unpkg.com"><script src="https://unpkg.com"></script><style>body{margin:0;font-family:system-ui,-apple-system,sans-serif;background:#f8fafc;color:#0f172a}.top{background:#0f172a;color:#fff;padding:14px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;padding:14px 20px}.c{background:#fff;border:1px solid #e2e8f0;border-radius:10px;padding:10px 14px}.lbl{font-size:11px;font-weight:700;color:#64748b;text-transform:uppercase}.val{font-size:18px;font-weight:800;margin-top:3px}#map{height:calc(100vh - 165px);width:100%}</style></head><body><div class="top"><div><strong id="t-title">Live Shipment Tracking</strong><div id="t-sub" style="font-size:12px;color:#94a3b8;">Connecting to live GPS...</div></div><span id="t-exp" style="font-size:12px;background:#1e293b;padding:5px 10px;border-radius:99px;">Live</span></div><div class="cards"><div class="c"><div class="lbl">Destination</div><div class="val" id="t-dest">--</div></div><div class="c"><div class="lbl">Estimated Arrival</div><div class="val" style="color:#2563eb" id="t-eta">--</div></div><div class="c"><div class="lbl">Remaining Dist</div><div class="val" id="t-dist">--</div></div><div class="c"><div class="lbl">Live Speed</div><div class="val" id="t-spd">--</div></div></div><div id="map"></div><script>const tok=location.pathname.split("/").pop();const map=L.map("map").setView([30.37,69.34],6);L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",{attribution:"OSM"}).addTo(map);let vm=null,dm=null,rl=null,fit=false;async function load(){const r=await fetch("/api/public/track/"+tok);if(!r.ok){document.body.innerHTML="<div style=padding:40px;text-align:center><h2>Tracking Link Expired or Revoked</h2><p>Please contact your dispatcher for an updated link.</p></div>";return;}const d=await r.json();document.getElementById("t-title").textContent=d.vehicle_name+(d.shipment_ref?" • Ref: "+d.shipment_ref:"");document.getElementById("t-sub").textContent=(d.customer_name?"Customer: "+d.customer_name+" • ":"")+(d.address||"Live GPS Telemetry");document.getElementById("t-exp").textContent="Expires: "+d.expires_at;document.getElementById("t-dest").textContent=d.dest_name||"Assigned Zone";document.getElementById("t-eta").textContent=d.eta_mins!=null?d.eta_mins+" min ("+d.eta_clock+")":"--";document.getElementById("t-dist").textContent=d.distance_km!=null?d.distance_km+" km":"--";document.getElementById("t-spd").textContent=d.speed_kmh+" km/h";const b=[];if(d.lat&&d.lng){if(!vm)vm=L.circleMarker([d.lat,d.lng],{radius:9,color:"#0f172a",fillColor:"#16a34a",fillOpacity:1,weight:2}).addTo(map);else vm.setLatLng([d.lat,d.lng]);b.push([d.lat,d.lng]);}if(d.dest_lat&&d.dest_lng){if(!dm)dm=L.marker([d.dest_lat,d.dest_lng]).bindPopup(d.dest_name||"Destination").addTo(map);b.push([d.dest_lat,d.dest_lng]);}if(b.length>=2){try{const rr=await fetch("https://project-osrm.org"+d.lng+","+d.lat+";"+d.dest_lng+","+d.dest_lat+"?overview=full&geometries=geojson");const rd=await rr.json();const pts=rd.routes[0].geometry.coordinates.map(c=>[c[1],c[0]]);if(rl)map.removeLayer(rl);rl=L.polyline(pts,{color:"#2563eb",weight:4}).addTo(map);}catch(e){}}if(b.length&&!fit){map.fitBounds(b,{padding:[40,40],maxZoom:13});fit=true;}}load();setInterval(load,15000);</script></body></html>'
