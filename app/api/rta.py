from app.core.module_guard import require_module
import asyncio
from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.db import get_db
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
router = APIRouter(prefix="/api/rta", tags=list(("Compliance",)), dependencies=list((Depends(require_portal_session),)))
_rta_ready, _rta_lock = False, asyncio.Lock()
async def ensure_rta_tables(db: AsyncSession):
    global _rta_ready
    if _rta_ready: return
    async with _rta_lock:
        if _rta_ready: return
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.compliance_documents (id SERIAL PRIMARY KEY, entity_type VARCHAR(20) NOT NULL DEFAULT 'vehicle', device_id INTEGER, driver_id INTEGER, plate_or_name VARCHAR(120) NOT NULL, region_mode VARCHAR(12) NOT NULL DEFAULT 'GLOBAL', country_code VARCHAR(12) DEFAULT 'GLOBAL', currency_code VARCHAR(10) DEFAULT 'USD', doc_type VARCHAR(80) NOT NULL, doc_number VARCHAR(80), authority VARCHAR(80), issue_date DATE, expiry_date DATE NOT NULL, fee_amount NUMERIC(12,2) DEFAULT 0, status VARCHAR(30) DEFAULT 'Valid', notes TEXT, created_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.mtag_transactions (id SERIAL PRIMARY KEY, device_id INTEGER, vehicle_name VARCHAR(120) NOT NULL, country_code VARCHAR(12) DEFAULT 'GLOBAL', currency_code VARCHAR(10) DEFAULT 'USD', mtag_id VARCHAR(60), plaza_name VARCHAR(120) NOT NULL, corridor VARCHAR(80) DEFAULT 'Highway', amount NUMERIC(10,2) NOT NULL DEFAULT 0, balance_after NUMERIC(12,2), tx_time TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.echallans (id SERIAL PRIMARY KEY, device_id INTEGER, vehicle_name VARCHAR(120) NOT NULL, country_code VARCHAR(12) DEFAULT 'GLOBAL', currency_code VARCHAR(10) DEFAULT 'USD', challan_no VARCHAR(80) NOT NULL, authority VARCHAR(80) DEFAULT 'Traffic Authority', violation_type VARCHAR(120) NOT NULL, location VARCHAR(150), fine_amount NUMERIC(10,2) NOT NULL DEFAULT 0, status VARCHAR(30) DEFAULT 'Unpaid', issued_at TIMESTAMP DEFAULT NOW(), paid_at TIMESTAMP)"))
        for tbl in ("compliance_documents", "mtag_transactions", "echallans"):
            await db.execute(text(f"ALTER TABLE business.{tbl} ADD COLUMN IF NOT EXISTS country_code VARCHAR(12) DEFAULT 'GLOBAL', ADD COLUMN IF NOT EXISTS currency_code VARCHAR(10) DEFAULT 'USD'"))
        await db.commit(); _rta_ready = True
RULES = [
    ("USA", "USD", ("dot", "fmcsa", "e-zpass", "ezpass", "fastrak", "sunpass", "i-95", "i-10", "dmv")),
    ("UK", "GBP", ("dvsa", "mot", "dvla", "m25", "m1", "dartford", "london", "manchester", "tfl")),
    ("UAE", "AED", ("rta", "salik", "mulkiya", "darb", "dubai", "abu dhabi", "sharjah", "uae")),
    ("PAK", "PKR", ("excise", "mve", "psca", "nhmp", "m-tag", "mtag", "m-2", "m-9", "sindh", "punjab", "karachi", "lahore")),
    ("EU", "EUR", ("tuv", "dekra", "adr", "autobahn", "vignette", "berlin", "paris", "madrid")),
    ("KSA", "SAR", ("saso", "naql", "riyadh", "jeddah", "dammam", "saudi")),
    ("IND", "INR", ("rto", "fastag", "nhai", "mumbai", "delhi", "india")),
]
async def detect_jurisdiction(blob: str, device_id: Optional[int], db: AsyncSession):
    low = (blob or "").lower()
    for cc, cur, kws in RULES:
        if any(k in low for k in kws): return cc, cur
    if device_id:
        pos = (await db.execute(text("SELECT p.latitude, p.longitude FROM public.tc_devices d JOIN public.tc_positions p ON p.id = d.positionid WHERE d.id = :did"), {"did": device_id})).mappings().first()
        if pos and pos.get("latitude") is not None:
            lat, lng = float(pos["latitude"]), float(pos["longitude"])
            if 23.5 <= lat <= 37.2 and 60.8 <= lng <= 77.5: return "PAK", "PKR"
            if 22.5 <= lat <= 26.2 and 51.5 <= lng <= 56.5: return "UAE", "AED"
            if 16.0 <= lat <= 32.2 and 34.5 <= lng <= 55.7: return "KSA", "SAR"
            if 24.5 <= lat <= 49.5 and -125.0 <= lng <= -66.5: return "USA", "USD"
            if 49.8 <= lat <= 58.7 and -8.2 <= lng <= 1.8: return "UK", "GBP"
            if 36.0 <= lat <= 60.0 and -9.5 <= lng <= 25.0: return "EU", "EUR"
    return "GLOBAL", "USD"
class ComplianceDocIn(BaseModel):
    entity_type: str = "vehicle"; device_id: Optional[int] = None; driver_id: Optional[int] = None; plate_or_name: str; doc_type: str; doc_number: Optional[str] = ""; authority: Optional[str] = ""; issue_date: Optional[str] = None; expiry_date: str; fee_amount: float = 0; notes: Optional[str] = ""
class MTagIn(BaseModel):
    device_id: Optional[int] = None; vehicle_name: str; mtag_id: Optional[str] = ""; plaza_name: str; corridor: str = ""; amount: float; balance_after: Optional[float] = None
class ChallanIn(BaseModel):
    device_id: Optional[int] = None; vehicle_name: str; challan_no: str; authority: str = ""; violation_type: str; location: Optional[str] = ""; fine_amount: float; status: str = "Unpaid"
@router.get("/options")
async def get_rta_options(q: str = "", db: AsyncSession = Depends(get_db)):
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"vehicles": [], "drivers": []}
    term = f"%{q.strip()}%"
    sql = text("SELECT id, name, uniqueid FROM public.tc_devices WHERE (:sids_null OR id = ANY(:sids)) AND (:q = '%%' OR name ILIKE :q OR uniqueid ILIKE :q) ORDER BY lastupdate DESC NULLS LAST LIMIT 50")
    veh_list = list({"id": int(r.get("id")), "name": r.get("name") or r.get("uniqueid") or f"Device {r.get('id')}"} for r in (await db.execute(sql, {"q": term, "sids_null": sids is None, "sids": sids or []})).mappings().all())
    drv_res = await db.execute(text("SELECT id, name FROM business.driver WHERE (:sids_null OR traccar_device_id = ANY(:sids)) ORDER BY name ASC LIMIT 200"), {"sids_null": sids is None, "sids": sids or []})
    return {"vehicles": veh_list, "drivers": list(dict(r) for r in drv_res.mappings().all())}
@router.get("/summary")
async def get_rta_summary(db: AsyncSession = Depends(get_db)):
    await ensure_rta_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"kpis": {"total_docs": 0, "valid_docs": 0, "expiring_30d": 0, "expired_docs": 0, "mtag_spend": 0.0, "unpaid_challans": 0, "unpaid_fine_amount": 0.0}, "documents": [], "mtag": [], "challans": []}
    today = date.today(); expired = expiring_30 = valid = 0; enriched_docs = list()
    for d in (await db.execute(text("SELECT * FROM business.compliance_documents WHERE (:sids_null OR device_id = ANY(:sids)) ORDER BY expiry_date ASC"), {"sids_null": sids is None, "sids": sids or []})).mappings().all():
        item = dict(d); days_left = (item.get("expiry_date") - today).days if item.get("expiry_date") else 999; item["days_left"] = days_left
        if item.get("country_code") in (None, "", "GLOBAL") and item.get("region_mode") in ("PK", "UAE"): item["country_code"] = "PAK" if item["region_mode"] == "PK" else "UAE"; item["currency_code"] = "PKR" if item["region_mode"] == "PK" else "AED"
        if days_left < 0: item["computed_status"] = "Expired"; expired += 1
        elif days_left <= 30: item["computed_status"] = "Expiring Soon"; expiring_30 += 1
        else: item["computed_status"] = "Valid"; valid += 1
        enriched_docs.append(item)
    mtags = list(dict(r) for r in (await db.execute(text("SELECT * FROM business.mtag_transactions WHERE (:sids_null OR device_id = ANY(:sids)) ORDER BY tx_time DESC LIMIT 100"), {"sids_null": sids is None, "sids": sids or []})).mappings().all())
    challans = list(dict(r) for r in (await db.execute(text("SELECT * FROM business.echallans WHERE (:sids_null OR device_id = ANY(:sids)) ORDER BY issued_at DESC LIMIT 100"), {"sids_null": sids is None, "sids": sids or []})).mappings().all())
    unpaid = list(c for c in challans if (c.get("status") or "").lower() != "paid")
    return {"kpis": {"total_docs": len(enriched_docs), "valid_docs": valid, "expiring_30d": expiring_30, "expired_docs": expired, "mtag_spend": round(sum(float(x.get("amount") or 0) for x in mtags), 2), "unpaid_challans": len(unpaid), "unpaid_fine_amount": round(sum(float(c.get("fine_amount") or 0) for c in unpaid), 2)}, "documents": enriched_docs, "mtag": mtags, "challans": challans}
@router.post("/documents")
async def create_compliance_doc(payload: ComplianceDocIn, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (payload.get('device_id') or payload.get('traccar_device_id')) if isinstance(payload, dict) else (getattr(payload, 'device_id', None) or getattr(payload, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_rta_tables(db); cc, cur = await detect_jurisdiction(f"{payload.authority} {payload.doc_type} {payload.doc_number} {payload.notes}", payload.device_id, db)
    iss = date.fromisoformat(payload.issue_date) if payload.issue_date else None; exp = date.fromisoformat(payload.expiry_date)
    new_id = (await db.execute(text("INSERT INTO business.compliance_documents (entity_type, device_id, driver_id, plate_or_name, region_mode, country_code, currency_code, doc_type, doc_number, authority, issue_date, expiry_date, fee_amount, notes) VALUES (:et,:did,:drid,:pn,:cc,:cc,:cur,:dt,:dn,:au,:iss,:exp,:fee,:nt) RETURNING id"), {"et": payload.entity_type, "did": payload.device_id, "drid": payload.driver_id, "pn": payload.plate_or_name, "cc": cc, "cur": cur, "dt": payload.doc_type, "dn": payload.doc_number, "au": payload.authority, "iss": iss, "exp": exp, "fee": payload.fee_amount, "nt": payload.notes})).scalar()
    await db.commit(); return {"status": "created", "id": new_id, "detected_country": cc, "currency": cur}
@router.post("/mtag")
async def add_mtag_tx(payload: MTagIn, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (payload.get('device_id') or payload.get('traccar_device_id')) if isinstance(payload, dict) else (getattr(payload, 'device_id', None) or getattr(payload, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_rta_tables(db); cc, cur = await detect_jurisdiction(f"{payload.mtag_id} {payload.corridor} {payload.plaza_name}", payload.device_id, db)
    new_id = (await db.execute(text("INSERT INTO business.mtag_transactions (device_id, vehicle_name, country_code, currency_code, mtag_id, plaza_name, corridor, amount, balance_after) VALUES (:did,:vn,:cc,:cur,:mid,:pl,:co,:am,:ba) RETURNING id"), {"did": payload.device_id, "vn": payload.vehicle_name, "cc": cc, "cur": cur, "mid": payload.mtag_id, "pl": payload.plaza_name, "co": payload.corridor, "am": payload.amount, "ba": payload.balance_after})).scalar()
    await db.commit(); return {"status": "created", "id": new_id, "detected_country": cc, "currency": cur}
@router.post("/echallans")
async def add_echallan(payload: ChallanIn, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (payload.get('device_id') or payload.get('traccar_device_id')) if isinstance(payload, dict) else (getattr(payload, 'device_id', None) or getattr(payload, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_rta_tables(db); cc, cur = await detect_jurisdiction(f"{payload.authority} {payload.location} {payload.violation_type} {payload.challan_no}", payload.device_id, db)
    new_id = (await db.execute(text("INSERT INTO business.echallans (device_id, vehicle_name, country_code, currency_code, challan_no, authority, violation_type, location, fine_amount, status) VALUES (:did,:vn,:cc,:cur,:cn,:au,:vt,:lo,:fa,:st) RETURNING id"), {"did": payload.device_id, "vn": payload.vehicle_name, "cc": cc, "cur": cur, "cn": payload.challan_no, "au": payload.authority, "vt": payload.violation_type, "lo": payload.location, "fa": payload.fine_amount, "st": payload.status})).scalar()
    await db.commit(); return {"status": "created", "id": new_id, "detected_country": cc, "currency": cur}
@router.delete("/documents/{doc_id}")
async def delete_compliance_doc(doc_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_rta_tables(db); await db.execute(text("DELETE FROM business.compliance_documents WHERE id = :id"), {"id": doc_id}); await db.commit(); return {"status": "deleted", "id": doc_id}
@router.post("/dispatch-workshop/{doc_id}", dependencies=[Depends(require_module("compliance"))])
async def dispatch_compliance_to_workshop(doc_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_rta_tables(db); doc = (await db.execute(text("SELECT * FROM business.compliance_documents WHERE id = :id"), {"id": doc_id})).mappings().first()
    if not doc: raise HTTPException(404, "Compliance record not found")
    did = int(doc.get("device_id") or 0)
    if not did: raise HTTPException(400, "Link a vehicle before dispatching to Workshop")
    title = f"Compliance: {doc.get('doc_type')} ({doc.get('plate_or_name')})"
    existing = (await db.execute(text("SELECT id, status FROM business.work_orders WHERE vehicle_id = :did AND title = :ttl AND status NOT IN ('Completed', 'Cancelled') ORDER BY id DESC LIMIT 1"), {"did": did, "ttl": title})).mappings().first()
    if existing: return {"created": False, "work_order_id": existing.get("id"), "status": existing.get("status"), "message": f"WO-{existing.get('id')} ({existing.get('status')}) already active."}
    wo_id = (await db.execute(text("INSERT INTO business.work_orders (vehicle_id, type, status, priority, title, description) VALUES (:did, 'Compliance', 'Pending', 'High', :ttl, :desc) RETURNING id"), {"did": did, "ttl": title, "desc": f"Dispatched from Compliance Center. Doc #{doc.get('doc_number') or 'N/A'}, Expiry: {doc.get('expiry_date')}"})).scalar()
    await db.commit(); return {"created": True, "work_order_id": wo_id, "status": "Pending", "message": f"Created WO-{wo_id} in Workshop!"}
@router.patch("/echallans/{challan_id}/pay")
async def mark_challan_paid(challan_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_rta_tables(db); await db.execute(text("UPDATE business.echallans SET status = 'Paid', paid_at = NOW() WHERE id = :id"), {"id": challan_id}); await db.commit(); return {"status": "paid", "id": challan_id}
