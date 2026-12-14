from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from app.db import get_db
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.services import live_vehicles
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
import asyncio, math, re

planner_router = APIRouter(dependencies=[Depends(require_portal_session)])
_planner_ready = False
_planner_lock = asyncio.Lock()


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_") or "type_item"


def _ser_dt(val):
    return val.isoformat() if isinstance(val, datetime) else (str(val) if val is not None else None)


async def ensure_planner_tables(db: AsyncSession):
    global _planner_ready
    if _planner_ready:
        return
    async with _planner_lock:
        if _planner_ready:
            return
        await db.execute(text("SELECT pg_advisory_xact_lock(724002)"))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_types (
                id SERIAL PRIMARY KEY, name VARCHAR NOT NULL, slug VARCHAR NOT NULL, category VARCHAR,
                priority VARCHAR DEFAULT 'medium', default_interval_km DOUBLE PRECISION DEFAULT 0,
                default_interval_days INTEGER DEFAULT 0, default_engine_hours DOUBLE PRECISION,
                color VARCHAR DEFAULT '#3b82f6', description TEXT, is_system BOOLEAN DEFAULT FALSE,
                is_active BOOLEAN DEFAULT TRUE, is_deleted BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_planner_types_slug ON planner_types (LOWER(slug)) WHERE is_deleted = FALSE"))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_rules (
                id SERIAL PRIMARY KEY, name VARCHAR NOT NULL, type_id INTEGER NOT NULL, description TEXT,
                trigger_km DOUBLE PRECISION, trigger_days INTEGER, trigger_hours DOUBLE PRECISION,
                trigger_manual BOOLEAN DEFAULT FALSE, grace_km DOUBLE PRECISION DEFAULT 0, grace_days INTEGER DEFAULT 0,
                priority VARCHAR DEFAULT 'medium', rule_order INTEGER DEFAULT 0,
                min_interval_km DOUBLE PRECISION, max_interval_km DOUBLE PRECISION,
                min_interval_days INTEGER, max_interval_days INTEGER, is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_templates (
                id SERIAL PRIMARY KEY, name VARCHAR NOT NULL, vehicle_category VARCHAR, description TEXT,
                estimated_service_cost DOUBLE PRECISION, estimated_annual_maint DOUBLE PRECISION,
                is_system BOOLEAN DEFAULT FALSE, is_active BOOLEAN DEFAULT TRUE, is_archived BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_template_rules (
                id SERIAL PRIMARY KEY, template_id INTEGER NOT NULL, rule_id INTEGER NOT NULL,
                execution_order INTEGER DEFAULT 0, override_km DOUBLE PRECISION, override_days INTEGER,
                override_hours DOUBLE PRECISION, override_priority VARCHAR, is_enabled BOOLEAN DEFAULT TRUE
            );
        """))
        await db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_planner_tmpl_rule ON planner_template_rules (template_id, rule_id)"))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_vehicle_plans (
                id SERIAL PRIMARY KEY, device_id INTEGER NOT NULL, template_id INTEGER, name VARCHAR NOT NULL,
                description TEXT, is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_planner_plan_device ON planner_vehicle_plans (device_id)"))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_plan_overrides (
                id SERIAL PRIMARY KEY, plan_id INTEGER NOT NULL, rule_id INTEGER NOT NULL, type_id INTEGER NOT NULL,
                override_km DOUBLE PRECISION, override_days INTEGER, override_hours DOUBLE PRECISION,
                override_priority VARCHAR, is_enabled BOOLEAN DEFAULT TRUE, reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_history (
                id SERIAL PRIMARY KEY, entity_type VARCHAR, entity_id INTEGER, field_name VARCHAR,
                old_value TEXT, new_value TEXT, reason TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS maintenance_logs (
                id SERIAL PRIMARY KEY, device_id INTEGER NOT NULL, schedule_id INTEGER,
                service_value DOUBLE PRECISION DEFAULT 0, service_type VARCHAR DEFAULT 'scheduled',
                workshop_id INTEGER, technician VARCHAR, cost DOUBLE PRECISION DEFAULT 0,
                notes TEXT, service_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS planner_type_parts (
                id SERIAL PRIMARY KEY,
                type_id INTEGER NOT NULL,
                part_id INTEGER NOT NULL,
                quantity_required DOUBLE PRECISION DEFAULT 1,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """))
        await db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_planner_type_part ON planner_type_parts (type_id, part_id)"))
        cnt = (await db.execute(text("SELECT COUNT(*) FROM planner_types"))).scalar() or 0
        if cnt == 0:
            seeds = [
                ("Oil Change", "oil_change", "engine", "high", 5000, 180, 250, "#3b82f6", "Engine oil and filter replacement"),
                ("Brake Pads", "brake_pads", "brakes", "critical", 25000, 365, None, "#ef4444", "Front and rear brake pad replacement"),
                ("Tire Rotation", "tire_rotation", "tires", "medium", 10000, 180, None, "#10b981", "Tire rotation and pressure balance"),
                ("Transmission Fluid", "transmission_fluid", "transmission", "high", 40000, 730, None, "#8b5cf6", "Transmission fluid drain and refill"),
                ("General Inspection", "general_inspection", "general", "medium", 10000, 90, None, "#06b6d4", "Multi-point safety inspection"),
                ("Air Filter", "air_filter", "engine", "low", 15000, 365, 500, "#f59e0b", "Engine intake and cabin air filter"),
                ("Spark Plugs", "spark_plugs", "engine", "medium", 30000, 730, None, "#6366f1", "Ignition spark plug replacement"),
                ("Wheel Alignment", "wheel_alignment", "tires", "low", 15000, 365, None, "#14b8a6", "4-wheel alignment and suspension check"),
            ]
            for name, slug, cat, prio, km, days, hrs, color, desc in seeds:
                await db.execute(text("""
                    INSERT INTO planner_types (name, slug, category, priority, default_interval_km, default_interval_days, default_engine_hours, color, description, is_system, is_active, is_deleted)
                    VALUES (:name, :slug, :cat, :prio, :km, :days, :hrs, :color, :desc, TRUE, TRUE, FALSE)
                """), {"name": name, "slug": slug, "cat": cat, "prio": prio, "km": km, "days": days, "hrs": hrs, "color": color, "desc": desc})
        rcnt = (await db.execute(text("SELECT COUNT(*) FROM planner_rules"))).scalar() or 0
        if rcnt == 0:
            trows = (await db.execute(text("SELECT id, name, default_interval_km, default_interval_days, default_engine_hours, priority FROM planner_types WHERE is_deleted = FALSE ORDER BY id"))).mappings().all()
            for idx, tr in enumerate(trows):
                await db.execute(text("""
                    INSERT INTO planner_rules (name, type_id, description, trigger_km, trigger_days, trigger_hours, trigger_manual, grace_km, grace_days, priority, rule_order, is_active)
                    VALUES (:name, :tid, :desc, :km, :days, :hrs, FALSE, 500, 7, :prio, :ord, TRUE)
                """), {"name": f"Standard {tr['name']} Interval", "tid": tr["id"], "desc": f"Default rule for {tr['name']}", "km": tr["default_interval_km"] or None, "days": tr["default_interval_days"] or None, "hrs": tr["default_engine_hours"], "prio": tr["priority"] or "medium", "ord": idx + 1})
        await db.commit()
        await db.execute(text("ALTER TABLE maintenance_logs ADD COLUMN IF NOT EXISTS engine_hours DOUBLE PRECISION"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS vehicle_fault_alerts (id SERIAL PRIMARY KEY, tc_event_id INTEGER UNIQUE, device_id INTEGER NOT NULL, vehicle_name VARCHAR, event_type VARCHAR, fault_code VARCHAR, severity VARCHAR DEFAULT 'high', description TEXT, status VARCHAR DEFAULT 'open', work_order_id INTEGER, event_time TIMESTAMP, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS planner_sync_state (key VARCHAR PRIMARY KEY, val VARCHAR)"))
        await db.execute(text("INSERT INTO planner_sync_state (key, val) SELECT 'last_tc_event_id', COALESCE((SELECT MAX(id)::text FROM public.tc_events), '0') ON CONFLICT (key) DO NOTHING"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS driver_safety_scores (id SERIAL PRIMARY KEY, driver_id INTEGER NOT NULL, driver_name VARCHAR, vehicle_id INTEGER, vehicle_name VARCHAR, window_days INTEGER DEFAULT 30, safety_score INTEGER DEFAULT 100, overspeed_count INTEGER DEFAULT 0, hard_braking_count INTEGER DEFAULT 0, hard_accel_count INTEGER DEFAULT 0, hard_cornering_count INTEGER DEFAULT 0, accident_count INTEGER DEFAULT 0, risk_tier VARCHAR DEFAULT 'Elite', coaching_tip TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE (driver_id, window_days))"))
        await db.execute(text("ALTER TABLE vehicle_fault_alerts ADD COLUMN IF NOT EXISTS occurrence_count INTEGER DEFAULT 1"))
        await db.execute(text("ALTER TABLE vehicle_fault_alerts ADD COLUMN IF NOT EXISTS last_seen TIMESTAMP"))
        _planner_ready = True


async def _log_history(db: AsyncSession, et: str, eid: int, fn: str, ov, nv, rs: str = None):
    await db.execute(text("INSERT INTO planner_history (entity_type, entity_id, field_name, old_value, new_value, reason) VALUES (:et, :eid, :fn, :ov, :nv, :rs)"),
                     {"et": et, "eid": eid, "fn": fn, "ov": None if ov is None else str(ov), "nv": None if nv is None else str(nv), "rs": rs})


class TypeCreate(BaseModel):
    name: str
    slug: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = "medium"
    default_interval_km: Optional[float] = 0
    default_interval_days: Optional[int] = 0
    default_engine_hours: Optional[float] = None
    color: Optional[str] = "#3b82f6"
    description: Optional[str] = None


class RuleCreate(BaseModel):
    name: str
    type_id: int
    description: Optional[str] = None
    trigger_km: Optional[float] = None
    trigger_days: Optional[int] = None
    trigger_hours: Optional[float] = None
    trigger_manual: Optional[bool] = False
    grace_km: Optional[float] = 0
    grace_days: Optional[int] = 0
    priority: Optional[str] = "medium"
    rule_order: Optional[int] = 0
    min_interval_km: Optional[float] = None
    max_interval_km: Optional[float] = None
    min_interval_days: Optional[int] = None
    max_interval_days: Optional[int] = None
    is_active: Optional[bool] = True


class TemplateCreate(BaseModel):
    name: str
    vehicle_category: Optional[str] = None
    description: Optional[str] = None
    estimated_service_cost: Optional[float] = None
    estimated_annual_maint: Optional[float] = None
    is_active: Optional[bool] = True
class TemplateRuleAssign(BaseModel):
    rule_id: int
    execution_order: Optional[int] = 0
    override_km: Optional[float] = None
    override_days: Optional[int] = None
    override_hours: Optional[float] = None
    override_priority: Optional[str] = None
    is_enabled: Optional[bool] = True
class PlanCreate(BaseModel):
    device_id: int
    name: str
    description: Optional[str] = None
    is_active: Optional[bool] = True
    template_id: Optional[int] = None
class PlanAssignTemplate(BaseModel):
    device_id: int
    template_id: int
class PlanBulkAssign(BaseModel):
    device_ids: List[int]
    template_id: int
class OverrideCreate(BaseModel):
    rule_id: int
    type_id: int
    override_km: Optional[float] = None
    override_days: Optional[int] = None
    override_hours: Optional[float] = None
    override_priority: Optional[str] = None
    is_enabled: Optional[bool] = True
    reason: Optional[str] = None
class MaintenanceLogCreate(BaseModel):
    device_id: int
    schedule_id: Optional[int] = None
    service_value: Optional[float] = 0
    service_type: Optional[str] = "scheduled"
    workshop_id: Optional[int] = None
    technician: Optional[str] = ""
    cost: Optional[float] = 0
    notes: Optional[str] = ""


@planner_router.get("/planner/types/summary")
async def get_planner_types_summary(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("""
    SELECT COUNT(*) FILTER (WHERE is_deleted=FALSE) AS total,
    COUNT(*) FILTER (WHERE is_deleted=FALSE AND is_active=TRUE) AS active,
    COUNT(*) FILTER (WHERE is_deleted=FALSE AND is_active=FALSE) AS inactive,
    COUNT(*) FILTER (WHERE is_deleted=TRUE) AS deleted,
    COUNT(*) FILTER (WHERE is_deleted=FALSE AND is_system=TRUE) AS system
    FROM planner_types
    """))).mappings().first()
    return {k: int(r[k] or 0) for k in ("total", "active", "inactive", "deleted", "system")}


@planner_router.get("/planner/types/categories")
async def get_planner_type_categories(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    rows = (await db.execute(text("SELECT DISTINCT LOWER(TRIM(category)) FROM planner_types WHERE category IS NOT NULL AND TRIM(category)<>'' AND is_deleted=FALSE ORDER BY 1"))).scalars().all()
    return list(rows)


@planner_router.get("/planner/types")
async def get_planner_types(page: int = 1, page_size: int = 50, search: Optional[str] = None, category: Optional[str] = None, active_only: Optional[bool] = None, deleted_only: Optional[bool] = None, sort_by: str = "name", sort_order: str = "asc", db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    where, params = [], {}
    if deleted_only is True:
        where.append("is_deleted = TRUE")
    else:
        where.append("is_deleted = FALSE")
        if active_only is True:
            where.append("is_active = TRUE")
        elif active_only is False:
            where.append("is_active = FALSE")
            if search and search.strip():
                where.append("(LOWER(name) LIKE :q OR LOWER(slug) LIKE :q OR LOWER(COALESCE(category,'')) LIKE :q)")
                params["q"] = f"%{search.strip().lower()}%"
        if category and category.strip():
                    where.append("LOWER(COALESCE(category,'')) = :cat")
                    params["cat"] = category.strip().lower()
    wsql = " WHERE " + " AND ".join(where) if where else ""
    col = {"name": "name", "category": "category", "default_interval_km": "default_interval_km", "default_interval_days": "default_interval_days", "priority": "priority", "updated_at": "updated_at"}.get(sort_by, "name")
    direction = "DESC" if str(sort_order).lower() == "desc" else "ASC"
    total = (await db.execute(text(f"SELECT COUNT(*) FROM planner_types{wsql}"), params)).scalar() or 0
    params.update({"limit": page_size, "offset": (page - 1) * page_size})
    rows = (await db.execute(text(f"SELECT * FROM planner_types{wsql} ORDER BY {col} {direction} NULLS LAST, id ASC LIMIT :limit OFFSET :offset"), params)).mappings().all()
    items = [{**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
    return {"items": items, "total": int(total), "page": page, "total_pages": max(1, math.ceil(total / page_size))}


@planner_router.get("/planner/types/{type_id}")
async def get_planner_type_detail(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("SELECT * FROM planner_types WHERE id = :id"), {"id": type_id})).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="Maintenance type not found")
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}


@planner_router.post("/planner/types")
async def create_planner_type(body: TypeCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
        slug = _slugify(body.slug or name)
        if (await db.execute(text("SELECT id FROM planner_types WHERE LOWER(slug)=:s AND is_deleted=FALSE"), {"s": slug})).first():
            slug = f"{slug}_{int(datetime.utcnow().timestamp())}"
            r = (await db.execute(text("""
            INSERT INTO planner_types (name, slug, category, priority, default_interval_km, default_interval_days, default_engine_hours, color, description, is_system, is_active, is_deleted)
            VALUES (:name, :slug, :cat, :prio, :km, :days, :hrs, :color, :desc, FALSE, TRUE, FALSE) RETURNING *
            """), {"name": name, "slug": slug, "cat": body.category.strip().lower() if body.category else None, "prio": body.priority or "medium", "km": body.default_interval_km or 0, "days": body.default_interval_days or 0, "hrs": body.default_engine_hours, "color": body.color or "#3b82f6", "desc": body.description})).mappings().first()
    await _log_history(db, "type", r["id"], "type_created", None, name, "Created maintenance type")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}


@planner_router.put("/planner/types/{type_id}")
async def update_planner_type(type_id: int, body: TypeCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT * FROM planner_types WHERE id=:id"), {"id": type_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Maintenance type not found")
        name = body.name.strip()
        r = (await db.execute(text("""
        UPDATE planner_types SET name=:name, slug=:slug, category=:cat, priority=:prio, default_interval_km=:km, default_interval_days=:days, default_engine_hours=:hrs, color=:color, description=:desc, updated_at=CURRENT_TIMESTAMP WHERE id=:id RETURNING *
        """), {"id": type_id, "name": name, "slug": _slugify(body.slug or ex["slug"] or name), "cat": body.category.strip().lower() if body.category else None, "prio": body.priority or "medium", "km": body.default_interval_km or 0, "days": body.default_interval_days or 0, "hrs": body.default_engine_hours, "color": body.color or "#3b82f6", "desc": body.description})).mappings().first()
    await _log_history(db, "type", type_id, "type_updated", ex["name"], name, "Updated maintenance type")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}


@planner_router.delete("/planner/types/{type_id}")
async def delete_planner_type(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT id, name, is_system FROM planner_types WHERE id=:id"), {"id": type_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Maintenance type not found")
        if ex["is_system"]:
            raise HTTPException(status_code=400, detail="System maintenance types cannot be deleted")
            await db.execute(text("UPDATE planner_types SET is_deleted=TRUE, is_active=FALSE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": type_id})
    await _log_history(db, "type", type_id, "type_deleted", ex["name"], "deleted", "Soft-deleted maintenance type")
    await db.commit()
    return {"status": "deleted", "id": type_id}


@planner_router.patch("/planner/types/{type_id}/restore")
async def restore_planner_type(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE planner_types SET is_deleted=FALSE, is_active=TRUE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": type_id})
    await _log_history(db, "type", type_id, "type_restored", "deleted", "active", "Restored type")
    await db.commit()
    return {"status": "restored", "id": type_id}


@planner_router.patch("/planner/types/{type_id}/activate")
async def activate_planner_type(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE planner_types SET is_active=TRUE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": type_id})
    await _log_history(db, "type", type_id, "type_status", "inactive", "active", "Activated type")
    await db.commit()
    return {"status": "active", "id": type_id}


@planner_router.patch("/planner/types/{type_id}/deactivate")
async def deactivate_planner_type(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE planner_types SET is_active=FALSE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": type_id})
    await _log_history(db, "type", type_id, "type_status", "active", "inactive", "Deactivated type")
    await db.commit()
    return {"status": "inactive", "id": type_id}


@planner_router.get("/planner/rules")
async def get_planner_rules(page: int = 1, page_size: int = 200, active_only: Optional[bool] = None, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    wsql = " WHERE r.is_active = TRUE" if active_only is True else ""
    total = (await db.execute(text(f"SELECT COUNT(*) FROM planner_rules r{wsql}"))).scalar() or 0
    rows = (await db.execute(text(f"SELECT r.*, t.name AS type_name FROM planner_rules r LEFT JOIN planner_types t ON t.id = r.type_id{wsql} ORDER BY r.rule_order ASC, r.id ASC LIMIT :limit OFFSET :offset"), {"limit": page_size, "offset": (page - 1) * page_size})).mappings().all()
    items = [{**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
    return {"items": items, "total": int(total)}


@planner_router.post("/planner/rules")
async def create_planner_rule(body: RuleCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("""INSERT INTO planner_rules (name, type_id, description, trigger_km, trigger_days, trigger_hours, trigger_manual, grace_km, grace_days, priority, rule_order, min_interval_km, max_interval_km, min_interval_days, max_interval_days, is_active)
    VALUES (:name, :tid, :desc, :tkm, :tdays, :thrs, :tman, :gkm, :gdays, :prio, :ord, :minkm, :maxkm, :mind, :maxd, :act) RETURNING *
    """), {"name": body.name.strip(), "tid": body.type_id, "desc": body.description, "tkm": body.trigger_km, "tdays": body.trigger_days, "thrs": body.trigger_hours, "tman": bool(body.trigger_manual), "gkm": body.grace_km or 0, "gdays": body.grace_days or 0, "prio": body.priority or "medium", "ord": body.rule_order or 0, "minkm": body.min_interval_km, "maxkm": body.max_interval_km, "mind": body.min_interval_days, "maxd": body.max_interval_days, "act": True if body.is_active is None else bool(body.is_active)})).mappings().first()
    await _log_history(db, "rule", r["id"], "rule_created", None, r["name"], "Created rule")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}
@planner_router.put("/planner/rules/{rule_id}")
async def update_planner_rule(rule_id: int, body: RuleCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT * FROM planner_rules WHERE id=:id"), {"id": rule_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Rule not found")
        r = (await db.execute(text("""
        UPDATE planner_rules SET name=:name, type_id=:tid, description=:desc, trigger_km=:tkm, trigger_days=:tdays, trigger_hours=:thrs, trigger_manual=:tman, grace_km=:gkm, grace_days=:gdays, priority=:prio, rule_order=:ord, min_interval_km=:minkm, max_interval_km=:maxkm, min_interval_days=:mind, max_interval_days=:maxd, is_active=:act, updated_at=CURRENT_TIMESTAMP WHERE id=:id RETURNING *
        """), {"id": rule_id, "name": body.name.strip(), "tid": body.type_id, "desc": body.description, "tkm": body.trigger_km, "tdays": body.trigger_days, "thrs": body.trigger_hours, "tman": bool(body.trigger_manual), "gkm": body.grace_km or 0, "gdays": body.grace_days or 0, "prio": body.priority or "medium", "ord": body.rule_order or 0, "minkm": body.min_interval_km, "maxkm": body.max_interval_km, "mind": body.min_interval_days, "maxd": body.max_interval_days, "act": True if body.is_active is None else bool(body.is_active)})).mappings().first()
    await _log_history(db, "rule", rule_id, "rule_updated", ex["name"], r["name"], "Updated rule")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}
@planner_router.delete("/planner/rules/{rule_id}")
async def delete_planner_rule(rule_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT id, name FROM planner_rules WHERE id=:id"), {"id": rule_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Rule not found")
        await db.execute(text("DELETE FROM planner_template_rules WHERE rule_id=:id"), {"id": rule_id})
        await db.execute(text("DELETE FROM planner_plan_overrides WHERE rule_id=:id"), {"id": rule_id})
        await db.execute(text("DELETE FROM planner_rules WHERE id=:id"), {"id": rule_id})
    await _log_history(db, "rule", rule_id, "rule_deleted", ex["name"], None, "Deleted rule")
    await db.commit()
    return {"status": "deleted", "id": rule_id}


@planner_router.post("/planner/templates/seed")
async def seed_planner_templates(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    if (await db.execute(text("SELECT COUNT(*) FROM planner_templates"))).scalar() > 0:
        return {"seeded": 0}
    rules = (await db.execute(text("SELECT id FROM planner_rules WHERE is_active = TRUE ORDER BY id"))).scalars().all()
    defaults = [
    ("Standard Light Vehicle Plan", "Car", "Preventive maintenance schedule for passenger cars", 8500, 34000, rules[:5]),
    ("Heavy Truck Fleet Plan", "Heavy Truck", "High-mileage maintenance for commercial trucks", 25000, 120000, rules),
    ("Delivery Van & Pickup Plan", "Van", "Routine urban fleet maintenance for vans and pickups", 12000, 48000, rules[:6]),
    ]
    for name, cat, desc, sc, ac, rlist in defaults:
        trow = (await db.execute(text("INSERT INTO planner_templates (name, vehicle_category, description, estimated_service_cost, estimated_annual_maint, is_system, is_active, is_archived) VALUES (:n,:c,:d,:s,:a,TRUE,TRUE,FALSE) RETURNING id"),
        {"n": name, "c": cat, "d": desc, "s": sc, "a": ac})).mappings().first()
        for idx, rid in enumerate(rlist):
            await db.execute(text("INSERT INTO planner_template_rules (template_id, rule_id, execution_order, is_enabled) VALUES (:tid,:rid,:ord,TRUE) ON CONFLICT DO NOTHING"),
            {"tid": trow["id"], "rid": rid, "ord": idx})
    await _log_history(db, "template", 0, "templates_seeded", None, "3 templates", "Seeded default templates")
    await db.commit()
    return {"seeded": len(defaults)}


@planner_router.get("/planner/validate")
async def validate_planner_templates(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    empty = (await db.execute(text("SELECT t.id FROM planner_templates t WHERE NOT EXISTS (SELECT 1 FROM planner_template_rules tr WHERE tr.template_id = t.id)"))).scalars().all()
    if empty:
        rules = (await db.execute(text("SELECT id FROM planner_rules WHERE is_active = TRUE ORDER BY id LIMIT 4"))).scalars().all()
        for tid in empty:
            for idx, rid in enumerate(rules):
                await db.execute(text("INSERT INTO planner_template_rules (template_id, rule_id, execution_order, is_enabled) VALUES (:tid,:rid,:ord,TRUE) ON CONFLICT DO NOTHING"), {"tid": tid, "rid": rid, "ord": idx})
    await db.commit()
    return {"valid": True, "repaired": len(empty)}


@planner_router.get("/planner/templates")
async def get_planner_templates(page: int = 1, page_size: int = 50, search: Optional[str] = None, category: Optional[str] = None, status: str = "all", active_only: Optional[bool] = None, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    where, params = [], {}
    if active_only is True or status == "active":
        where.append("t.is_active = TRUE AND t.is_archived = FALSE")
    elif status == "inactive":
        where.append("t.is_active = FALSE AND t.is_archived = FALSE")
    elif status == "archived":
        where.append("t.is_archived = TRUE")
        if search and search.strip():
            where.append("(LOWER(t.name) LIKE :q OR LOWER(COALESCE(t.description,'')) LIKE :q)")
            params["q"] = f"%{search.strip().lower()}%"
        if category and category.strip():
                where.append("LOWER(COALESCE(t.vehicle_category,'')) = :cat")
                params["cat"] = category.strip().lower()
    wsql = " WHERE " + " AND ".join(where) if where else ""
    total = (await db.execute(text(f"SELECT COUNT(*) FROM planner_templates t{wsql}"), params)).scalar() or 0
    params.update({"limit": page_size, "offset": (page - 1) * page_size})
    rows = (await db.execute(text(f"""
                SELECT t.*,
                COALESCE((SELECT COUNT(*) FROM planner_template_rules tr WHERE tr.template_id = t.id), 0) AS rule_count,
                COALESCE((SELECT COUNT(*) FROM planner_vehicle_plans vp WHERE vp.template_id = t.id AND vp.is_active = TRUE), 0) AS vehicle_count
                FROM planner_templates t{wsql} ORDER BY t.id ASC LIMIT :limit OFFSET :offset
                """), params)).mappings().all()
    cats = (await db.execute(text("SELECT DISTINCT vehicle_category FROM planner_templates WHERE vehicle_category IS NOT NULL AND TRIM(vehicle_category)<>'' ORDER BY 1"))).scalars().all()
    items = [{**dict(r), "category": r["vehicle_category"], "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
    return {"items": items, "total": int(total), "page": page, "total_pages": max(1, math.ceil(total / page_size)), "categories": list(cats)}


@planner_router.get("/planner/templates/{template_id}")
async def get_planner_template_detail(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    trow = (await db.execute(text("SELECT t.*, COALESCE((SELECT COUNT(*) FROM planner_vehicle_plans vp WHERE vp.template_id = t.id AND vp.is_active = TRUE), 0) AS vehicle_count FROM planner_templates t WHERE t.id = :id"), {"id": template_id})).mappings().first()
    if not trow:
        raise HTTPException(status_code=404, detail="Template not found")
    rrows = (await db.execute(text("""
        SELECT tr.*, r.name AS rule_name, r.type_id, r.trigger_km, r.trigger_days, r.trigger_hours, r.priority, ty.name AS type_name
        FROM planner_template_rules tr JOIN planner_rules r ON r.id = tr.rule_id LEFT JOIN planner_types ty ON ty.id = r.type_id
        WHERE tr.template_id = :tid ORDER BY tr.execution_order ASC, tr.id ASC
        """), {"tid": template_id})).mappings().all()
    rules = [{"id": rr["id"], "rule_id": rr["rule_id"], "execution_order": rr["execution_order"], "override_km": rr["override_km"], "override_days": rr["override_days"], "override_hours": rr["override_hours"], "override_priority": rr["override_priority"], "is_enabled": rr["is_enabled"], "rule": {"id": rr["rule_id"], "name": rr["rule_name"], "type_id": rr["type_id"], "type_name": rr["type_name"], "trigger_km": rr["trigger_km"], "trigger_days": rr["trigger_days"], "trigger_hours": rr["trigger_hours"], "priority": rr["priority"]}} for rr in rrows]
    vrows = (await db.execute(text("SELECT id, device_id, name, is_active FROM planner_vehicle_plans WHERE template_id = :tid ORDER BY id DESC"), {"tid": template_id})).mappings().all()
    return {**dict(trow), "created_at": _ser_dt(trow["created_at"]), "updated_at": _ser_dt(trow["updated_at"]), "rules": rules, "vehicles": [dict(v) for v in vrows]}


@planner_router.post("/planner/templates")
async def create_planner_template(body: TemplateCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("INSERT INTO planner_templates (name, vehicle_category, description, estimated_service_cost, estimated_annual_maint, is_system, is_active, is_archived) VALUES (:n,:c,:d,:s,:a,FALSE,:act,FALSE) RETURNING *"),
    {"n": body.name.strip(), "c": body.vehicle_category, "d": body.description, "s": body.estimated_service_cost, "a": body.estimated_annual_maint, "act": True if body.is_active is None else bool(body.is_active)})).mappings().first()
    await _log_history(db, "template", r["id"], "template_created", None, r["name"], "Created template")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}


@planner_router.put("/planner/templates/{template_id}")
async def update_planner_template(template_id: int, body: TemplateCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT * FROM planner_templates WHERE id=:id"), {"id": template_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Template not found")
        r = (await db.execute(text("UPDATE planner_templates SET name=:n, vehicle_category=:c, description=:d, estimated_service_cost=:s, estimated_annual_maint=:a, is_active=:act, updated_at=CURRENT_TIMESTAMP WHERE id=:id RETURNING *"),
        {"id": template_id, "n": body.name.strip(), "c": body.vehicle_category, "d": body.description, "s": body.estimated_service_cost, "a": body.estimated_annual_maint, "act": True if body.is_active is None else bool(body.is_active)})).mappings().first()
    await _log_history(db, "template", template_id, "template_updated", ex["name"], r["name"], "Updated template")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}


@planner_router.delete("/planner/templates/{template_id}")
async def delete_planner_template(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT id, name, is_system FROM planner_templates WHERE id=:id"), {"id": template_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Template not found")
        if ex["is_system"]:
            raise HTTPException(status_code=400, detail="System templates cannot be deleted")
            await db.execute(text("DELETE FROM planner_template_rules WHERE template_id=:id"), {"id": template_id})
            await db.execute(text("UPDATE planner_vehicle_plans SET template_id=NULL, is_active=FALSE WHERE template_id=:id"), {"id": template_id})
            await db.execute(text("DELETE FROM planner_templates WHERE id=:id"), {"id": template_id})
    await _log_history(db, "template", template_id, "template_deleted", ex["name"], None, "Deleted template")
    await db.commit()
    return {"status": "deleted", "id": template_id}


@planner_router.post("/planner/templates/{template_id}/duplicate")
async def duplicate_planner_template(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    src = (await db.execute(text("SELECT * FROM planner_templates WHERE id=:id"), {"id": template_id})).mappings().first()
    if not src:
        raise HTTPException(status_code=404, detail="Template not found")
        dup = (await db.execute(text("INSERT INTO planner_templates (name, vehicle_category, description, estimated_service_cost, estimated_annual_maint, is_system, is_active, is_archived) VALUES (:n,:c,:d,:s,:a,FALSE,TRUE,FALSE) RETURNING id"),
        {"n": f"{src['name']} (Copy)", "c": src["vehicle_category"], "d": src["description"], "s": src["estimated_service_cost"], "a": src["estimated_annual_maint"]})).mappings().first()
        for tr in (await db.execute(text("SELECT * FROM planner_template_rules WHERE template_id=:id"), {"id": template_id})).mappings().all():
            await db.execute(text("INSERT INTO planner_template_rules (template_id, rule_id, execution_order, override_km, override_days, override_hours, override_priority, is_enabled) VALUES (:tid,:rid,:ord,:okm,:odays,:ohrs,:oprio,:en)"),
            {"tid": dup["id"], "rid": tr["rule_id"], "ord": tr["execution_order"], "okm": tr["override_km"], "odays": tr["override_days"], "ohrs": tr["override_hours"], "oprio": tr["override_priority"], "en": tr["is_enabled"]})
    await _log_history(db, "template", dup["id"], "template_duplicated", src["name"], f"{src['name']} (Copy)", "Duplicated template")
    await db.commit()
    return {"status": "duplicated", "id": dup["id"]}
@planner_router.patch("/planner/templates/{template_id}/activate")
async def activate_planner_template(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE planner_templates SET is_active=TRUE, is_archived=FALSE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": template_id})
    await _log_history(db, "template", template_id, "template_status", "inactive", "active", "Activated template")
    await db.commit()
    return {"status": "active", "id": template_id}
@planner_router.patch("/planner/templates/{template_id}/deactivate")
async def deactivate_planner_template(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE planner_templates SET is_active=FALSE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": template_id})
    await _log_history(db, "template", template_id, "template_status", "active", "inactive", "Deactivated template")
    await db.commit()
    return {"status": "inactive", "id": template_id}
@planner_router.get("/planner/templates/{template_id}/rules")
async def get_template_rules_list(template_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    rows = (await db.execute(text("SELECT * FROM planner_template_rules WHERE template_id=:tid ORDER BY execution_order ASC"), {"tid": template_id})).mappings().all()
    return [dict(r) for r in rows]
@planner_router.post("/planner/templates/{template_id}/rules")
async def add_template_rule(template_id: int, body: TemplateRuleAssign, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("""
    INSERT INTO planner_template_rules (template_id, rule_id, execution_order, override_km, override_days, override_hours, override_priority, is_enabled)
    VALUES (:tid,:rid,:ord,:okm,:odays,:ohrs,:oprio,:en)
    ON CONFLICT (template_id, rule_id) DO UPDATE SET execution_order=EXCLUDED.execution_order, override_km=EXCLUDED.override_km, override_days=EXCLUDED.override_days, override_hours=EXCLUDED.override_hours, override_priority=EXCLUDED.override_priority, is_enabled=EXCLUDED.is_enabled
    """), {"tid": template_id, "rid": body.rule_id, "ord": body.execution_order or 0, "okm": body.override_km, "odays": body.override_days, "ohrs": body.override_hours, "oprio": body.override_priority, "en": True if body.is_enabled is None else bool(body.is_enabled)})
    await db.execute(text("UPDATE planner_templates SET updated_at=CURRENT_TIMESTAMP WHERE id=:tid"), {"tid": template_id})
    await db.commit()
    return {"status": "saved"}
@planner_router.delete("/planner/templates/{template_id}/rules/{rule_id}")
async def delete_template_rule(template_id: int, rule_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("DELETE FROM planner_template_rules WHERE template_id=:tid AND rule_id=:rid"), {"tid": template_id, "rid": rule_id})
    await db.commit()
    return {"status": "deleted"}


async def _compute_vehicle_due(db: AsyncSession, device_id: int, current_km: float, current_hours: float = 0.0):
    plan = (await db.execute(text("SELECT vp.*, t.name AS template_name, t.updated_at AS template_updated_at FROM planner_vehicle_plans vp LEFT JOIN planner_templates t ON t.id = vp.template_id WHERE vp.device_id = :did"), {"did": device_id})).mappings().first()
    last_logs = (await db.execute(text("SELECT schedule_id, service_value, engine_hours, service_date FROM maintenance_logs WHERE device_id = :did ORDER BY service_date DESC, id DESC"), {"did": device_id})).mappings().all()
    last_by_type = {lg["schedule_id"]: lg for lg in reversed(last_logs) if lg["schedule_id"]}
    if not plan or not plan["is_active"] or not plan["template_id"]:
        first_log = next(iter(last_logs), None)
        last_km = float(first_log["service_value"] or 0) if first_log else 0.0
        since_km = max(0.0, current_km - last_km) if (last_logs and current_km >= last_km) else (current_km % 5000.0)
        rem_km = max(0.0, 5000.0 - since_km)
        st = "overdue" if since_km >= 5000.0 else ("due_soon" if rem_km <= 500.0 else "healthy")
        return {"plan": dict(plan) if plan else None, "health_status": st, "next_service_km": round(rem_km, 1), "next_service_days": None, "next_service_hours": None, "items": [], "summary": {"total": 0, "healthy": 0, "due_soon": 0, "overdue": 0}}
    trules = (await db.execute(text("SELECT tr.rule_id, tr.override_km AS tmpl_km, tr.override_days AS tmpl_days, tr.override_priority AS tmpl_prio, tr.is_enabled AS tmpl_enabled, r.name AS rule_name, r.type_id, r.trigger_km, r.trigger_days, r.trigger_hours, r.priority, ty.name AS type_name FROM planner_template_rules tr JOIN planner_rules r ON r.id = tr.rule_id LEFT JOIN planner_types ty ON ty.id = r.type_id WHERE tr.template_id = :tid AND r.is_active = TRUE ORDER BY tr.execution_order ASC, r.rule_order ASC"), {"tid": plan["template_id"]})).mappings().all()
    ov_by_rule = {o["rule_id"]: o for o in (await db.execute(text("SELECT * FROM planner_plan_overrides WHERE plan_id = :pid"), {"pid": plan["id"]})).mappings().all()}
    now, items, min_km, min_days, min_hours, h_cnt, d_cnt, o_cnt = datetime.utcnow(), [], None, None, None, 0, 0, 0
    for tr in trules:
        ov = ov_by_rule.get(tr["rule_id"])
        if not (ov["is_enabled"] if ov is not None else tr["tmpl_enabled"]): continue
        km_int = ov["override_km"] if (ov and ov["override_km"] is not None) else (tr["tmpl_km"] if tr["tmpl_km"] is not None else tr["trigger_km"])
        days_int = ov["override_days"] if (ov and ov["override_days"] is not None) else (tr["tmpl_days"] if tr["tmpl_days"] is not None else tr["trigger_days"])
        hours_int = tr["trigger_hours"]
        prio = (ov["override_priority"] if ov and ov["override_priority"] else None) or tr["tmpl_prio"] or tr["priority"] or "medium"
        base = last_by_type.get(tr["type_id"])
        base_km = float(base["service_value"] or 0) if base else 0.0
        base_hrs = float(base["engine_hours"] or 0) if (base and base.get("engine_hours") is not None) else 0.0
        base_dt = base["service_date"] if (base and base["service_date"]) else plan["created_at"]
        km_rem = round(float(km_int) - (max(0.0, current_km - base_km) if current_km >= base_km else current_km), 1) if (km_int and km_int > 0) else None
        hours_rem = round(float(hours_int) - (max(0.0, current_hours - base_hrs) if current_hours >= base_hrs else current_hours), 1) if (hours_int and hours_int > 0 and current_hours > 0) else None
        days_rem = (int(days_int) - max(0, (now - (datetime.fromisoformat(base_dt.replace("Z", "")) if isinstance(base_dt, str) else base_dt)).days)) if (days_int and days_int > 0 and base_dt) else None
        if (km_rem is not None and km_rem <= 0) or (days_rem is not None and days_rem <= 0) or (hours_rem is not None and hours_rem <= 0): st = "overdue"; o_cnt += 1
        elif (km_rem is not None and km_int and km_rem <= max(500.0, km_int * 0.1)) or (days_rem is not None and days_rem <= 7) or (hours_rem is not None and hours_int and hours_rem <= max(25.0, float(hours_int) * 0.1)): st = "due_soon"; d_cnt += 1
        else: st = "healthy"; h_cnt += 1
        if km_rem is not None and (min_km is None or km_rem < min_km): min_km = km_rem
        if days_rem is not None and (min_days is None or days_rem < min_days): min_days = days_rem
        if hours_rem is not None and (min_hours is None or hours_rem < min_hours): min_hours = hours_rem
        items.append({"rule_id": tr["rule_id"], "type_id": tr["type_id"], "type_name": tr["type_name"], "rule_name": tr["rule_name"], "km_interval": km_int, "days_interval": days_int, "hours_interval": hours_int, "km_remaining": km_rem, "days_remaining": days_rem, "hours_remaining": hours_rem, "priority": prio, "overall_status": st})
    overall = "overdue" if o_cnt > 0 else ("due_soon" if d_cnt > 0 else "healthy")
    return {"plan": dict(plan), "health_status": overall, "next_service_km": max(0.0, min_km) if min_km is not None else None, "next_service_days": max(0, min_days) if min_days is not None else None, "next_service_hours": max(0.0, min_hours) if min_hours is not None else None, "items": items, "summary": {"total": len(items), "healthy": h_cnt, "due_soon": d_cnt, "overdue": o_cnt}}


@planner_router.get("/planner/plans")
async def list_planner_plans(device_id: Optional[int] = None, active_only: Optional[bool] = None, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"items": [], "total": 0}
    where, params = [], {}
    if sids is not None:
        where.append("vp.device_id = ANY(:sids)")
        params["sids"] = sids
    if device_id:
        where.append("vp.device_id = :did")
        params["did"] = device_id
        if active_only is True:
            where.append("vp.is_active = TRUE")
    wsql = " WHERE " + " AND ".join(where) if where else ""
    rows = (await db.execute(text(f"SELECT vp.*, t.name AS template_name FROM planner_vehicle_plans vp LEFT JOIN planner_templates t ON t.id = vp.template_id{wsql} ORDER BY vp.id DESC"), params)).mappings().all()
    items = [{**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
    return {"items": items, "total": len(items)}


@planner_router.get("/planner/vehicles-plans")
async def get_vehicles_with_plans(page: int = 1, page_size: int = 50, search: Optional[str] = None, status: str = "all", health: str = "all", category: str = "all", db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    plans_by_dev = {p["device_id"]: p for p in (await db.execute(text("SELECT vp.*, t.name AS template_name, t.updated_at AS template_updated_at FROM planner_vehicle_plans vp LEFT JOIN planner_templates t ON t.id = vp.template_id"))).mappings().all()}
    merged, cats, q = [], set(), (search or "").strip().lower()

    for v in vehicles:
        vid = int(v.get("id") or 0)
        vname = v.get("name") or f"Vehicle {vid}"
        uniq = str(v.get("uniqueId") or vid)
        vcat = v.get("category") or ""
        if vcat:
            cats.add(vcat)
        if q and q not in vname.lower() and q not in uniq.lower() and q != str(vid):
            continue
        if category and category.lower() != "all" and vcat.lower() != category.lower():
            continue
        p = plans_by_dev.get(vid)
        p_status = "Active" if (p and p["is_active"] and p["template_id"]) else ("Inactive" if p else "No Plan")
        if status and status.lower() != "all" and p_status.lower() != status.lower():
            continue
        current_km = round(float((v.get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
        current_hrs = round(float((v.get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)
        due = await _compute_vehicle_due(db, vid, current_km, current_hrs)
        if health and health.lower() != "all" and due["health_status"] != health.lower():
            continue
        merged.append({"id": vid, "uniqueId": uniq, "name": vname, "category": vcat or None, "model": v.get("model"), "phone": v.get("phone"), "status": v.get("status") or "offline", "current_km": current_km, "plan_id": p["id"] if p else None, "plan_name": p["name"] if p else None, "plan_is_active": bool(p["is_active"]) if p else False, "plan_status": p_status, "plan_created_at": _ser_dt(p["created_at"]) if p else None, "template_id": p["template_id"] if p else None, "template_name": p["template_name"] if p else None, "template_updated_at": _ser_dt(p["template_updated_at"]) if p else None, "health_status": due["health_status"], "next_service_km": due["next_service_km"], "next_service_days": due["next_service_days"]})

    total = len(merged)
    start = (page - 1) * page_size
    return {"items": merged[start:start + page_size], "total": total, "page": page, "total_pages": max(1, math.ceil(total / page_size)), "categories": sorted(cats)}


@planner_router.get("/planner/due-calculation/{device_id}")
async def get_vehicle_due_calculation(device_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh = next((v for v in vehicles if int(v.get("id") or 0) == device_id), None)
    current_km = round(float(((veh or {}).get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
    current_hrs = round(float(((veh or {}).get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)
    due = await _compute_vehicle_due(db, device_id, current_km, current_hrs)
    return {"device_id": device_id, "current_km": current_km, "health_status": due["health_status"], "items": due["items"], "summary": due["summary"]}


async def _upsert_vehicle_plan(db: AsyncSession, device_id: int, template_id: int, custom_name: Optional[str] = None, desc: Optional[str] = None, is_active: bool = True):
    tmpl = (await db.execute(text("SELECT id, name FROM planner_templates WHERE id = :id"), {"id": template_id})).mappings().first()
    if not tmpl:
        raise HTTPException(status_code=404, detail="Template not found")
    plan_name = custom_name or f"{tmpl['name']} (Vehicle #{device_id})"
    ex = (await db.execute(text("SELECT id, template_id FROM planner_vehicle_plans WHERE device_id = :did"), {"did": device_id})).mappings().first()
    if ex:
        await db.execute(text("UPDATE planner_vehicle_plans SET template_id=:tid, name=:n, description=COALESCE(:d,description), is_active=:a, updated_at=CURRENT_TIMESTAMP WHERE device_id=:did"), {"tid": template_id, "n": plan_name, "d": desc, "a": is_active, "did": device_id})
        await _log_history(db, "plan", ex["id"], "template_replaced", ex["template_id"], template_id, f"Assigned {tmpl['name']} to vehicle {device_id}")
        return ex["id"]
    row = (await db.execute(text("INSERT INTO planner_vehicle_plans (device_id, template_id, name, description, is_active) VALUES (:did,:tid,:n,:d,:a) RETURNING id"), {"did": device_id, "tid": template_id, "n": plan_name, "d": desc, "a": is_active})).mappings().first()
    await _log_history(db, "plan", row["id"], "template_assigned", None, template_id, f"Assigned {tmpl['name']} to vehicle {device_id}")
    return row["id"]


@planner_router.post("/planner/plans")
async def create_vehicle_plan(body: PlanCreate, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (body.get('device_id') or body.get('traccar_device_id')) if isinstance(body, dict) else (getattr(body, 'device_id', None) or getattr(body, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_planner_tables(db)
    if not body.template_id:
        raise HTTPException(status_code=400, detail="template_id is required")
    pid = await _upsert_vehicle_plan(db, body.device_id, body.template_id, body.name, body.description, bool(body.is_active))
    await db.commit()
    return {"id": pid, "status": "saved"}


@planner_router.post("/planner/plans/assign-template")
async def assign_template_to_vehicle(body: PlanAssignTemplate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    pid = await _upsert_vehicle_plan(db, body.device_id, body.template_id)
    await db.commit()
    return {"id": pid, "status": "assigned"}
@planner_router.post("/planner/plans/replace-template")
async def replace_vehicle_template(body: PlanAssignTemplate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    pid = await _upsert_vehicle_plan(db, body.device_id, body.template_id)
    await db.commit()
    return {"id": pid, "status": "replaced"}
@planner_router.post("/planner/plans/bulk-assign")
async def bulk_assign_template(body: PlanBulkAssign, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _ds = (body.get('device_ids') or body.get('traccar_device_ids') or []) if isinstance(body, dict) else (getattr(body, 'device_ids', None) or getattr(body, 'traccar_device_ids', None) or [])
    for _did in _ds:
        assert_device_in_scope(_did)
    await ensure_planner_tables(db)
    success, failed = [], []
    for did in body.device_ids:
        try:
            pid = await _upsert_vehicle_plan(db, int(did), body.template_id)
            success.append({"device_id": did, "plan_id": pid})
        except Exception as e:
            failed.append({"device_id": did, "error": str(e)})
    await db.commit()
    return {"success": success, "failed": failed}
@planner_router.post("/planner/plans/{plan_id}/unassign")
async def unassign_vehicle_template(plan_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT id, device_id, template_id FROM planner_vehicle_plans WHERE id=:id"), {"id": plan_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Plan not found")
        await db.execute(text("UPDATE planner_vehicle_plans SET template_id=NULL, is_active=FALSE, updated_at=CURRENT_TIMESTAMP WHERE id=:id"), {"id": plan_id})
        await db.execute(text("UPDATE planner_plan_overrides SET is_enabled=FALSE WHERE plan_id=:id"), {"id": plan_id})
    await _log_history(db, "plan", plan_id, "template_unassigned", ex["template_id"], None, f"Unassigned template from vehicle {ex['device_id']}")
    await db.commit()
    return {"status": "unassigned", "id": plan_id}
@planner_router.delete("/planner/plans/{plan_id}")
async def delete_vehicle_plan(plan_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    ex = (await db.execute(text("SELECT id, name FROM planner_vehicle_plans WHERE id=:id"), {"id": plan_id})).mappings().first()
    if not ex:
        raise HTTPException(status_code=404, detail="Plan not found")
        await db.execute(text("DELETE FROM planner_plan_overrides WHERE plan_id=:id"), {"id": plan_id})
        await db.execute(text("DELETE FROM planner_vehicle_plans WHERE id=:id"), {"id": plan_id})
    await _log_history(db, "plan", plan_id, "plan_deleted", ex["name"], None, "Deleted plan")
    await db.commit()
    return {"status": "deleted", "id": plan_id}
@planner_router.get("/planner/plans/{plan_id}/overrides")
async def get_plan_overrides(plan_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    rows = (await db.execute(text("SELECT o.*, t.name AS type_name, r.name AS rule_name FROM planner_plan_overrides o LEFT JOIN planner_types t ON t.id=o.type_id LEFT JOIN planner_rules r ON r.id=o.rule_id WHERE o.plan_id=:pid ORDER BY o.id DESC"), {"pid": plan_id})).mappings().all()
    return [{**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
@planner_router.post("/planner/plans/{plan_id}/overrides")
async def create_plan_override(plan_id: int, body: OverrideCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("INSERT INTO planner_plan_overrides (plan_id, rule_id, type_id, override_km, override_days, override_hours, override_priority, is_enabled, reason) VALUES (:pid,:rid,:tid,:okm,:odays,:ohrs,:oprio,:en,:rs) RETURNING *"),
    {"pid": plan_id, "rid": body.rule_id, "tid": body.type_id, "okm": body.override_km, "odays": body.override_days, "ohrs": body.override_hours, "oprio": body.override_priority, "en": True if body.is_enabled is None else bool(body.is_enabled), "rs": body.reason})).mappings().first()
    await _log_history(db, "override", r["id"], "override_created", None, f"rule={body.rule_id}", body.reason or "Created override")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}
@planner_router.put("/planner/overrides/{override_id}")
async def update_plan_override(override_id: int, body: OverrideCreate, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = (await db.execute(text("UPDATE planner_plan_overrides SET rule_id=:rid, type_id=:tid, override_km=:okm, override_days=:odays, override_hours=:ohrs, override_priority=:oprio, is_enabled=:en, reason=:rs, updated_at=CURRENT_TIMESTAMP WHERE id=:id RETURNING *"),
    {"id": override_id, "rid": body.rule_id, "tid": body.type_id, "okm": body.override_km, "odays": body.override_days, "ohrs": body.override_hours, "oprio": body.override_priority, "en": True if body.is_enabled is None else bool(body.is_enabled), "rs": body.reason})).mappings().first()
    if not r:
        raise HTTPException(status_code=404, detail="Override not found")
    await _log_history(db, "override", override_id, "override_updated", None, f"rule={body.rule_id}", body.reason or "Updated override")
    await db.commit()
    return {**dict(r), "created_at": _ser_dt(r["created_at"]), "updated_at": _ser_dt(r["updated_at"])}
@planner_router.delete("/planner/overrides/{override_id}")
async def delete_plan_override(override_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("DELETE FROM planner_plan_overrides WHERE id=:id"), {"id": override_id})
    await _log_history(db, "override", override_id, "override_deleted", str(override_id), None, "Deleted override")
    await db.commit()
    return {"status": "deleted", "id": override_id}
@planner_router.get("/planner/history")
async def get_planner_history(page: int = 1, page_size: int = 20, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    total = (await db.execute(text("SELECT COUNT(*) FROM planner_history"))).scalar() or 0
    rows = (await db.execute(text("SELECT * FROM planner_history ORDER BY id DESC LIMIT :limit OFFSET :offset"), {"limit": page_size, "offset": (page - 1) * page_size})).mappings().all()
    return {"items": [{**dict(r), "created_at": _ser_dt(r["created_at"])} for r in rows], "total": int(total)}
@planner_router.post("/planner/scheduler/recalculate")
async def recalculate_fleet_maintenance(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    total, healthy = len(vehicles), 0
    for v in vehicles:
        vid = int(v.get("id") or 0)
        current_km = round(float((v.get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
        if (await _compute_vehicle_due(db, vid, current_km, round(float((v.get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)))["health_status"] == "healthy":
            healthy += 1
            score = int((healthy / total) * 100) if total > 0 else 100
    await _log_history(db, "scheduler", 0, "recalculate", None, f"health={score}%", "Manual fleet recalculation")
    await db.commit()
    return {"status": "ok", "health_score": score, "total_vehicles": total}
@planner_router.get("/log")
async def list_maintenance_logs(device_id: Optional[int] = None, page_size: int = 20, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return {"items": [], "total": 0}
    clauses, params = [], {"limit": page_size}
    if sids is not None:
        clauses.append("l.device_id = ANY(:sids)")
        params["sids"] = sids
    if device_id:
        clauses.append("l.device_id = :did")
        params["did"] = device_id
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = (await db.execute(text(f"SELECT l.*, w.name AS workshop_name, t.name AS type_name FROM maintenance_logs l LEFT JOIN workshops w ON w.id=l.workshop_id LEFT JOIN planner_types t ON t.id=l.schedule_id{where} ORDER BY l.service_date DESC, l.id DESC LIMIT :limit"), params)).mappings().all()
    return {"items": [{**dict(r), "service_date": _ser_dt(r["service_date"])} for r in rows], "total": len(rows)}
@planner_router.post("/log")
async def create_maintenance_log(body: MaintenanceLogCreate, db: AsyncSession = Depends(get_db)):
    from app.core.admin_ui import assert_device_in_scope
    _d = (body.get('device_id') or body.get('traccar_device_id')) if isinstance(body, dict) else (getattr(body, 'device_id', None) or getattr(body, 'traccar_device_id', None))
    assert_device_in_scope(_d)
    await ensure_planner_tables(db)
    r = (await db.execute(text("INSERT INTO maintenance_logs (device_id, schedule_id, service_value, service_type, workshop_id, technician, cost, notes) VALUES (:did,:sid,:sval,:stype,:wid,:tech,:cost,:notes) RETURNING *"),
    {"did": body.device_id, "sid": body.schedule_id, "sval": body.service_value or 0, "stype": body.service_type or "scheduled", "wid": body.workshop_id, "tech": body.technician or "", "cost": body.cost or 0, "notes": body.notes or ""})).mappings().first()
    await _log_history(db, "log", r["id"], "service_logged", None, f"device={body.device_id}, km={body.service_value}", body.notes or "Recorded maintenance service")
    await db.commit()
    return {**dict(r), "service_date": _ser_dt(r["service_date"])}


async def reset_planner_on_job_complete(db: AsyncSession, work_order_id: int):
    await ensure_planner_tables(db)
    wo = (await db.execute(text("SELECT id, vehicle_id, type, total_cost, work_notes, workshop_id FROM work_orders WHERE id = :id"), {"id": work_order_id})).mappings().first()
    if not wo or not wo["vehicle_id"]:
        return None
    did = int(wo["vehicle_id"])
    wtype = (wo["type"] or "").strip().lower()
    wslug = _slugify(wtype)
    trow = (await db.execute(text("SELECT id, name FROM planner_types WHERE is_deleted = FALSE AND (LOWER(name) = :n OR LOWER(slug) = :s) LIMIT 1"), {"n": wtype, "s": wslug})).mappings().first()
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh = next((v for v in vehicles if int(v.get("id") or 0) == did), None)
    cur_km = round(float(((veh or {}).get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
    sched_id = trow["id"] if trow else None
    cur_hrs = round(float(((veh or {}).get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)
    await db.execute(
        text("INSERT INTO maintenance_logs (device_id, schedule_id, service_value, engine_hours, service_type, workshop_id, technician, cost, notes) VALUES (:did, :sid, :km, :hrs, 'work_order', :wid, 'Workshop', :cost, :notes)"),
        {"did": did, "sid": sched_id, "km": cur_km, "hrs": cur_hrs, "wid": wo["workshop_id"], "cost": float(wo["total_cost"] or 0), "notes": f"Auto-reset from approved WO-{work_order_id}: {wo['work_notes'] or wo['type'] or ''}"},
    )
    await _log_history(db, "plan", did, "auto_reset_on_approve", None, f"WO-{work_order_id} @ {cur_km} km", f"Reset baseline for {trow['name'] if trow else (wo['type'] or 'service')}")
    return {"device_id": did, "schedule_id": sched_id, "reset_km": cur_km}


async def run_automated_planner_cycle(db: AsyncSession):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    tmpls = (await db.execute(text("SELECT id, name, vehicle_category FROM planner_templates WHERE is_active = TRUE AND is_archived = FALSE AND vehicle_category IS NOT NULL AND TRIM(vehicle_category) <> '' ORDER BY id ASC"))).mappings().all()
    tmpl_by_cat = {}
    for t in tmpls:
        c = t["vehicle_category"].strip().lower()
        if c not in tmpl_by_cat:
            tmpl_by_cat[c] = t
    existing_plans = {p["device_id"]: p for p in (await db.execute(text("SELECT device_id, template_id, is_active FROM planner_vehicle_plans"))).mappings().all()}
    auto_assigned = 0
    for v in vehicles:
        did = int(v.get("id") or 0)
        if not did or did in existing_plans:
            continue
        vcat = (v.get("category") or "").strip().lower()
        if vcat and vcat in tmpl_by_cat:
            await _upsert_vehicle_plan(db, did, tmpl_by_cat[vcat]["id"])
            auto_assigned += 1

    active_devs = [r["device_id"] for r in (await db.execute(text("SELECT device_id FROM planner_vehicle_plans WHERE is_active = TRUE AND template_id IS NOT NULL"))).mappings().all()]
    veh_map = {int(v.get("id") or 0): v for v in vehicles}
    workshops = (await db.execute(text("SELECT id, name, latitude, longitude, capacity FROM workshops WHERE is_active = TRUE ORDER BY id ASC"))).mappings().all()
    w_id = workshops[0]["id"] if workshops else None
    w_name = workshops[0]["name"] if workshops else "Unassigned"
    created_wos = 0

    for did in active_devs:
        v = veh_map.get(did)
        if not v:
            continue
        cur_km = round(float((v.get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
        cur_hrs = round(float((v.get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)
        due = await _compute_vehicle_due(db, did, cur_km, cur_hrs)
        for item in due["items"]:
            is_due_trigger = item["overall_status"] == "overdue" or (item["overall_status"] == "due_soon" and item["priority"] == "critical")
            if not is_due_trigger:
                continue
            tname = item["type_name"] or item["rule_name"] or "Preventive Maintenance"
            open_wo = (await db.execute(text("SELECT id FROM work_orders WHERE vehicle_id = :did AND LOWER(COALESCE(type,'')) = :tp AND status NOT IN ('Completed', 'Cancelled') LIMIT 1"), {"did": did, "tp": tname.strip().lower()})).first()
            if open_wo:
                continue
            prio = "Critical" if item["overall_status"] == "overdue" else "High"
            desc = f"Auto-scheduled ({item['overall_status']}): {item['rule_name']} | KM rem: {item['km_remaining']} | Days rem: {item['days_remaining']} | Hours rem: {item['hours_remaining']}"
            ins = (await db.execute(
                text("INSERT INTO work_orders (vehicle_id, workshop_id, workshop_name, type, status, priority, title, description) VALUES (:did, :wid, :wname, :tp, 'Pending', :prio, :title, :desc) RETURNING id"),
                {"did": did, "wid": w_id, "wname": w_name, "tp": tname, "prio": prio, "title": f"Auto: {tname} ({v.get('name') or did})", "desc": desc},
            )).mappings().first()
            await _log_history(db, "scheduler", ins["id"], "auto_wo_created", None, f"WO-{ins['id']} for vehicle {did}", desc)
            created_wos += 1

    await sync_vins_from_traccar(db)
    dtc_res = await sync_traccar_fault_alerts(db, vehicles)
    await compute_driver_safety_scores(db, 30, vehicles)
    await compute_driver_safety_scores(db, 7, vehicles)
    await db.commit()
    return {"auto_assigned": auto_assigned, "created_work_orders": created_wos + dtc_res["diagnostic_wos_created"], "dtc_alerts_logged": dtc_res["alerts_logged"]}


async def run_planner_automation_loop(session_factory, interval_seconds: int = 900):
    await asyncio.sleep(45)
    while True:
        try:
            async with session_factory() as db:
                res = await run_automated_planner_cycle(db)
                if res["auto_assigned"] or res["created_work_orders"]:
                    print(f"[planner-auto] cycle complete: {res}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[planner-auto] cycle error: {exc}")
        await asyncio.sleep(interval_seconds)


class TypePartLink(BaseModel):
    part_id: int
    quantity_required: float = 1.0
    notes: Optional[str] = None


@planner_router.get("/planner/types/{type_id}/parts")
async def get_planner_type_parts(type_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    rows = (await db.execute(text("""
        SELECT tp.id, tp.type_id, tp.part_id, tp.quantity_required, tp.notes,
               pi.name AS part_name, pi.part_number, pi.unit, pi.quantity AS in_stock, pi.unit_price
        FROM planner_type_parts tp
        JOIN parts_inventory pi ON pi.id = tp.part_id
        WHERE tp.type_id = :tid AND pi.is_active = TRUE
        ORDER BY pi.name ASC
    """), {"tid": type_id})).mappings().all()
    return [dict(r) for r in rows]


@planner_router.post("/planner/types/{type_id}/parts")
async def link_planner_type_part(type_id: int, body: TypePartLink, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    if body.quantity_required <= 0:
        raise HTTPException(status_code=400, detail="quantity_required must be greater than 0")
    trow = (await db.execute(text("SELECT id, name FROM planner_types WHERE id = :id"), {"id": type_id})).mappings().first()
    prow = (await db.execute(text("SELECT id, name FROM parts_inventory WHERE id = :id AND is_active = TRUE"), {"id": body.part_id})).mappings().first()
    if not trow or not prow:
        raise HTTPException(status_code=404, detail="Maintenance type or part not found")
    await db.execute(text("""
        INSERT INTO planner_type_parts (type_id, part_id, quantity_required, notes)
        VALUES (:tid, :pid, :qty, :notes)
        ON CONFLICT (type_id, part_id) DO UPDATE
        SET quantity_required = EXCLUDED.quantity_required, notes = EXCLUDED.notes
    """), {"tid": type_id, "pid": body.part_id, "qty": float(body.quantity_required), "notes": body.notes})
    await _log_history(db, "type_part", type_id, "part_linked", None, f"{prow['name']} x{body.quantity_required}", f"Linked part to {trow['name']}")
    await db.commit()
    return {"status": "saved", "type_id": type_id, "part_id": body.part_id}


@planner_router.delete("/planner/types/{type_id}/parts/{part_id}")
async def unlink_planner_type_part(type_id: int, part_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("DELETE FROM planner_type_parts WHERE type_id = :tid AND part_id = :pid"), {"tid": type_id, "pid": part_id})
    await _log_history(db, "type_part", type_id, "part_unlinked", str(part_id), None, "Unlinked part from maintenance type")
    await db.commit()
    return {"status": "deleted"}


@planner_router.get("/planner/parts-forecast")
async def get_planner_parts_forecast(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    map_rows = (await db.execute(text("""
        SELECT tp.id, tp.type_id, tp.part_id, tp.quantity_required, tp.notes,
               pt.name AS type_name,
               pi.name AS part_name, pi.part_number, pi.unit, pi.quantity AS in_stock, pi.min_level, pi.unit_price, pi.supplier
        FROM planner_type_parts tp
        JOIN planner_types pt ON pt.id = tp.type_id AND pt.is_deleted = FALSE
        JOIN parts_inventory pi ON pi.id = tp.part_id AND pi.is_active = TRUE
        ORDER BY pt.name ASC, pi.name ASC
    """))).mappings().all()

    parts_by_type = {}
    for m in map_rows:
        parts_by_type.setdefault(m["type_id"], []).append(dict(m))

    active_plans = (await db.execute(text("SELECT device_id FROM planner_vehicle_plans WHERE is_active = TRUE AND template_id IS NOT NULL"))).mappings().all()
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): v for v in vehicles}

    demand = {}
    due_services = 0
    for ap in active_plans:
        did = int(ap["device_id"])
        v = veh_map.get(did)
        if not v:
            continue
        cur_km = round(float((v.get("attributes") or {}).get("totalDistance", 0) or 0) / 1000.0, 1)
        cur_hrs = round(float((v.get("attributes") or {}).get("hours", 0) or 0) / 3600000.0, 1)
        due = await _compute_vehicle_due(db, did, cur_km, cur_hrs)
        vname = v.get("name") or f"Vehicle {did}"
        for item in due["items"]:
            if item["overall_status"] not in ("overdue", "due_soon"):
                continue
            due_services += 1
            for pm in parts_by_type.get(item["type_id"], []):
                pid = pm["part_id"]
                if pid not in demand:
                    demand[pid] = {
                        "part_id": pid,
                        "part_name": pm["part_name"],
                        "part_number": pm["part_number"] or "-",
                        "unit": pm["unit"] or "pcs",
                        "in_stock": float(pm["in_stock"] or 0),
                        "min_level": float(pm["min_level"] or 0),
                        "unit_price": float(pm["unit_price"] or 0),
                        "supplier": pm["supplier"] or "-",
                        "required_qty": 0.0,
                        "affected_vehicles": [],
                    }
                demand[pid]["required_qty"] += float(pm["quantity_required"] or 0)
                demand[pid]["affected_vehicles"].append(f"{vname} ({pm['type_name']} - {item['overall_status']})")

    items = []
    shortage_cnt = 0
    total_reorder_cost = 0.0
    for d in sorted(demand.values(), key=lambda x: (x["in_stock"] - x["required_qty"])):
        req = round(d["required_qty"], 2)
        stk = round(d["in_stock"], 2)
        shortage = round(max(0.0, req - stk), 2)
        reorder_cost = round(shortage * d["unit_price"], 2)
        if shortage > 0:
            shortage_cnt += 1
            total_reorder_cost += reorder_cost
            st = "Shortage"
        elif (stk - req) <= d["min_level"]:
            st = "Low Buffer"
        else:
            st = "In Stock"
        items.append({
            **d,
            "required_qty": req,
            "in_stock": stk,
            "shortage_qty": shortage,
            "reorder_cost": reorder_cost,
            "status": st,
        })

    return {
        "summary": {
            "due_services": due_services,
            "unique_parts_needed": len(items),
            "shortage_items": shortage_cnt,
            "estimated_reorder_cost": round(total_reorder_cost, 2),
        },
        "items": items,
        "mappings": [dict(m) for m in map_rows],
    }


CRITICAL_FAULT_KEYWORDS = {"checkengine", "fault", "dtc", "powercut", "poweroff", "lowbattery", "temperature", "overheating", "oilpressure", "tampering", "gpsantennacut", "jamming", "accident", "sos"}

async def sync_traccar_fault_alerts(db: AsyncSession, vehicles: Optional[list] = None):
    await ensure_planner_tables(db)
    import json as _json
    if vehicles is None:
        vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): v for v in vehicles}
    first_ws = (await db.execute(text("SELECT id, name FROM workshops WHERE is_active = TRUE ORDER BY id ASC LIMIT 1"))).mappings().first()
    w_id = first_ws["id"] if first_ws else None
    w_name = first_ws["name"] if first_ws else "Unassigned"
    st_row = (await db.execute(text("SELECT val FROM planner_sync_state WHERE key = 'last_tc_event_id'"))).mappings().first()
    last_id = int(st_row["val"]) if (st_row and st_row["val"] and str(st_row["val"]).isdigit()) else 0
    ev_rows = (await db.execute(text("SELECT id, type, eventtime, deviceid, attributes FROM public.tc_events WHERE id > :lid AND type IN ('alarm', 'fault') ORDER BY id ASC LIMIT 500"), {"lid": last_id})).mappings().all()
    max_seen, alerts_logged, wos_created = last_id, 0, 0
    for ev in ev_rows:
        eid = int(ev["id"])
        if eid > max_seen: max_seen = eid
        raw_attr = ev["attributes"]
        try: attrs = raw_attr if isinstance(raw_attr, dict) else (_json.loads(raw_attr) if raw_attr else {})
        except Exception: attrs = {}
        code = str(attrs.get("alarm") or attrs.get("fault") or attrs.get("dtc") or ev["type"] or "fault").strip()
        code_norm = code.lower().replace("_", "").replace("-", "").replace(" ", "")
        if not any(k in code_norm for k in CRITICAL_FAULT_KEYWORDS) and not code_norm.startswith(("p0", "p1", "p2", "p3", "b0", "c0", "u0")):
            continue
        did = int(ev["deviceid"] or 0)
        vname = (veh_map.get(did) or {}).get("name") or f"Vehicle {did}"
        sev = "Critical" if any(x in code_norm for x in ("checkengine", "overheating", "oilpressure", "powercut", "p0")) else "High"
        desc = f"Live OBD/Traccar {ev['type']} alert ({code}) detected at {ev['eventtime']}"
        open_wo = (await db.execute(text("SELECT id FROM work_orders WHERE vehicle_id = :did AND LOWER(COALESCE(type,'')) = 'dtc diagnostic' AND status NOT IN ('Completed', 'Cancelled') LIMIT 1"), {"did": did})).mappings().first()
        wo_id = open_wo["id"] if open_wo else None
        if not wo_id:
            ins_wo = (await db.execute(text("INSERT INTO work_orders (vehicle_id, workshop_id, workshop_name, type, status, priority, title, description) VALUES (:did, :wid, :wname, 'DTC Diagnostic', 'Pending', :prio, :title, :desc) RETURNING id"), {"did": did, "wid": w_id, "wname": w_name, "prio": sev, "title": f"DTC Fault [{code}]: {vname}", "desc": desc})).mappings().first()
            wo_id = ins_wo["id"]
            wos_created += 1
        ex_op = (await db.execute(text("SELECT id FROM vehicle_fault_alerts WHERE device_id = :did AND LOWER(COALESCE(fault_code,'')) = :fc AND status = 'open' ORDER BY id ASC LIMIT 1"), {"did": did, "fc": code.lower()})).mappings().first()
        if ex_op:
            await db.execute(text("UPDATE vehicle_fault_alerts SET occurrence_count = COALESCE(occurrence_count, 1) + 1, last_seen = :etime, description = :desc WHERE id = :id"), {"etime": ev["eventtime"], "desc": desc, "id": ex_op["id"]})
            ins_al = None
        else:
            ins_al = (await db.execute(text("INSERT INTO vehicle_fault_alerts (tc_event_id, device_id, vehicle_name, event_type, fault_code, severity, description, status, work_order_id, event_time, last_seen, occurrence_count) VALUES (:eid, :did, :vname, :etype, :code, :sev, :desc, 'open', :woid, :etime, :etime, 1) ON CONFLICT (tc_event_id) DO NOTHING RETURNING id"), {"eid": eid, "did": did, "vname": vname, "etype": ev["type"], "code": code, "sev": sev, "desc": desc, "woid": wo_id, "etime": ev["eventtime"]})).first()
        if ins_al:
            alerts_logged += 1
            await _log_history(db, "dtc_monitor", wo_id, "dtc_alert_created", None, f"WO-{wo_id} [{code}]", desc)
    if max_seen > last_id:
        await db.execute(text("UPDATE planner_sync_state SET val = :v WHERE key = 'last_tc_event_id'"), {"v": str(max_seen)})
    return {"scanned_events": len(ev_rows), "alerts_logged": alerts_logged, "diagnostic_wos_created": wos_created}

@planner_router.get("/planner/fault-alerts")
async def get_planner_fault_alerts(status: str = "all", db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return []
    clauses, params = [], {}
    if sids is not None:
        clauses.append("device_id = ANY(:sids)")
        params["sids"] = sids
    if status != "all":
        clauses.append("status = :st")
        params["st"] = status
    w = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = (await db.execute(text(f"SELECT * FROM vehicle_fault_alerts{w} ORDER BY id DESC LIMIT 200"), params)).mappings().all()
    items = [{**dict(r), "event_time": _ser_dt(r["event_time"]), "created_at": _ser_dt(r["created_at"])} for r in rows]
    return {"items": items, "summary": {"total": len(items), "open": sum(1 for x in items if x["status"] == "open"), "critical": sum(1 for x in items if x["status"] == "open" and (x["severity"] or "").lower() == "critical")}}

@planner_router.post("/planner/fault-alerts/sync")
async def trigger_fault_alerts_sync(db: AsyncSession = Depends(get_db)):
    res = await sync_traccar_fault_alerts(db)
    await db.commit()
    return {"status": "ok", **res}

@planner_router.post("/planner/fault-alerts/{alert_id}/resolve")
async def resolve_fault_alert(alert_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    await db.execute(text("UPDATE vehicle_fault_alerts SET status = 'resolved' WHERE id = :id"), {"id": alert_id})
    await db.commit()
    return {"status": "resolved", "id": alert_id}


def _build_coaching_tip(os_cnt: int, hb_cnt: int, ha_cnt: int, hc_cnt: int, ac_cnt: int) -> str:
    if ac_cnt > 0:
        return "Critical: Impact/accident alarm logged — schedule immediate safety review and defensive driving check."
    penalties = [
        (os_cnt * 3.0, "Reduce highway overspeeding — maintain posted speed limits to cut fuel burn and stopping distance."),
        (hb_cnt * 2.5, "Increase following distance and anticipate traffic early to avoid harsh braking."),
        (hc_cnt * 2.0, "Slow down before entering turns to eliminate harsh cornering forces."),
        (ha_cnt * 1.5, "Ease smoothly onto the throttle from stops to reduce rapid acceleration events."),
    ]
    top_pen, top_tip = max(penalties, key=lambda x: x[0])
    if top_pen <= 0:
        return "Excellent driving discipline — zero harsh events recorded in this window."
    return top_tip

async def compute_driver_safety_scores(db: AsyncSession, window_days: int = 30, vehicles: Optional[list] = None):
    await ensure_planner_tables(db)
    import json as _json
    if vehicles is None:
        vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): v for v in vehicles}

    drivers = (await db.execute(text("""
        SELECT d.id AS driver_id, d.name AS driver_name,
               (SELECT dva.vehicle_id FROM business.driver_vehicle_assignment dva
                WHERE dva.driver_id = d.id AND (dva.unassigned_at IS NULL OR LOWER(COALESCE(dva.status,'')) = 'active')
                ORDER BY dva.id DESC LIMIT 1) AS vehicle_id
        FROM business.driver d ORDER BY d.id ASC
    """))).mappings().all()

    ev_rows = (await db.execute(text("""
        SELECT deviceid, type, attributes
        FROM public.tc_events
        WHERE eventtime >= NOW() - (:days || ' days')::interval
          AND (type IN ('alarm', 'deviceOverspeed') OR attributes ILIKE '%hard%' OR attributes ILIKE '%overspeed%' OR attributes ILIKE '%accident%')
    """), {"days": str(int(window_days))})).mappings().all()

    counts_by_dev = {}
    for ev in ev_rows:
        did = int(ev["deviceid"] or 0)
        if not did:
            continue
        c = counts_by_dev.setdefault(did, {"os": 0, "hb": 0, "ha": 0, "hc": 0, "ac": 0})
        raw = ev["attributes"]
        try:
            attrs = raw if isinstance(raw, dict) else (_json.loads(raw) if raw else {})
        except Exception:
            attrs = {}
        tag = f"{ev['type'] or ''} {attrs.get('alarm') or ''}".lower()
        if "overspeed" in tag:
            c["os"] += 1
        elif "hardbraking" in tag or "braking" in tag:
            c["hb"] += 1
        elif "hardacceleration" in tag or "acceleration" in tag:
            c["ha"] += 1
        elif "hardcornering" in tag or "cornering" in tag:
            c["hc"] += 1
        elif "accident" in tag:
            c["ac"] += 1

    results = []
    for drv in drivers:
        dr_id = int(drv["driver_id"])
        dr_name = drv["driver_name"] or f"Driver {dr_id}"
        vid = int(drv["vehicle_id"]) if drv["vehicle_id"] else None
        vname = (veh_map.get(vid) or {}).get("name") if vid else None
        c = counts_by_dev.get(vid, {"os": 0, "hb": 0, "ha": 0, "hc": 0, "ac": 0}) if vid else {"os": 0, "hb": 0, "ha": 0, "hc": 0, "ac": 0}
        deduction = (c["os"] * 3.0) + (c["hb"] * 2.5) + (c["ha"] * 1.5) + (c["hc"] * 2.0) + (c["ac"] * 10.0)
        score = max(0, min(100, int(round(100.0 - deduction))))
        tier = "Elite" if score >= 90 else ("Good" if score >= 75 else "Needs Coaching")
        tip = _build_coaching_tip(c["os"], c["hb"], c["ha"], c["hc"], c["ac"])
        await db.execute(text("""
            INSERT INTO driver_safety_scores (driver_id, driver_name, vehicle_id, vehicle_name, window_days, safety_score, overspeed_count, hard_braking_count, hard_accel_count, hard_cornering_count, accident_count, risk_tier, coaching_tip, updated_at)
            VALUES (:drid, :drname, :vid, :vname, :wd, :sc, :os, :hb, :ha, :hc, :ac, :tier, :tip, CURRENT_TIMESTAMP)
            ON CONFLICT (driver_id, window_days) DO UPDATE SET
                driver_name = EXCLUDED.driver_name, vehicle_id = EXCLUDED.vehicle_id, vehicle_name = EXCLUDED.vehicle_name,
                safety_score = EXCLUDED.safety_score, overspeed_count = EXCLUDED.overspeed_count,
                hard_braking_count = EXCLUDED.hard_braking_count, hard_accel_count = EXCLUDED.hard_accel_count,
                hard_cornering_count = EXCLUDED.hard_cornering_count, accident_count = EXCLUDED.accident_count,
                risk_tier = EXCLUDED.risk_tier, coaching_tip = EXCLUDED.coaching_tip, updated_at = CURRENT_TIMESTAMP
        """), {"drid": dr_id, "drname": dr_name, "vid": vid, "vname": vname, "wd": int(window_days), "sc": score, "os": c["os"], "hb": c["hb"], "ha": c["ha"], "hc": c["hc"], "ac": c["ac"], "tier": tier, "tip": tip})
        results.append({"driver_id": dr_id, "driver_name": dr_name, "vehicle_id": vid, "vehicle_name": vname, "window_days": int(window_days), "safety_score": score, "overspeed_count": c["os"], "hard_braking_count": c["hb"], "hard_accel_count": c["ha"], "hard_cornering_count": c["hc"], "accident_count": c["ac"], "risk_tier": tier, "coaching_tip": tip})

    results.sort(key=lambda r: (-r["safety_score"], r["driver_name"]))
    return results

@planner_router.get("/safety/leaderboard")
async def get_safety_leaderboard(days: int = 30, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    wd = 7 if days == 7 else 30
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0: return []
    if sids is not None:
        rows = (await db.execute(text("SELECT * FROM driver_safety_scores WHERE window_days = :wd AND device_id = ANY(:sids) ORDER BY safety_score DESC, driver_name ASC"), {"wd": wd, "sids": sids})).mappings().all()
    else:
        rows = (await db.execute(text("SELECT * FROM driver_safety_scores WHERE window_days = :wd ORDER BY safety_score DESC, driver_name ASC"), {"wd": wd})).mappings().all()
    if not rows:
        items = await compute_driver_safety_scores(db, wd)
        await db.commit()
    else:
        items = [{**dict(r), "updated_at": _ser_dt(r["updated_at"])} for r in rows]
    avg_sc = round(sum(x["safety_score"] for x in items) / len(items), 1) if items else 100.0
    elite = sum(1 for x in items if x["safety_score"] >= 90)
    coaching = sum(1 for x in items if x["safety_score"] < 75)
    return {"items": items, "summary": {"total_drivers": len(items), "avg_score": avg_sc, "elite_count": elite, "coaching_needed": coaching, "window_days": wd}}

@planner_router.post("/safety/recalculate")
async def recalculate_safety_scores(days: int = 30, db: AsyncSession = Depends(get_db)):
    wd = 7 if days == 7 else 30
    items = await compute_driver_safety_scores(db, wd)
    await db.commit()
    return {"status": "ok", "window_days": wd, "updated_drivers": len(items)}
@planner_router.post("/planner/fault-alerts/resolve-all")
async def resolve_all_fault_alerts(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    r = await db.execute(text("UPDATE vehicle_fault_alerts SET status = 'resolved' WHERE status = 'open'"))
    await db.commit()
    return {"status": "resolved_all", "updated": r.rowcount or 0}


@planner_router.get("/analytics/tco")
async def get_fleet_tco_analytics(db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)

    wo_rows = (await db.execute(text("""
        SELECT w.vehicle_id,
               COUNT(w.id) AS wo_count,
               COALESCE(SUM(w.total_cost), 0) AS total_maint_cost,
               COALESCE(SUM(w.labour_cost), 0) AS total_labour_cost,
               COALESCE(SUM(w.parts_cost), 0) AS total_parts_cost,
               COALESCE(SUM(
                   EXTRACT(EPOCH FROM (
                       CURRENT_TIMESTAMP - w.created_at
                   )) / 3600.0
               ), 0) AS downtime_hours
        FROM work_orders w
        WHERE w.vehicle_id IS NOT NULL
        GROUP BY w.vehicle_id
    """))).mappings().all()
    wo_by_vid = {int(r["vehicle_id"]): dict(r) for r in wo_rows}

    items = []
    tot_maint = 0.0
    tot_km = 0.0
    tot_downtime = 0.0
    outliers = 0

    for v in vehicles:
        vid = int(v.get("id") or 0)
        if not vid:
            continue
        attrs = v.get("attributes") or {}
        odo_km = round(float(attrs.get("totalDistance", 0) or 0) / 1000.0, 1)
        eng_hrs = round(float(attrs.get("hours", 0) or 0) / 3600000.0, 1)
        w = wo_by_vid.get(vid) or {"wo_count": 0, "total_maint_cost": 0.0, "total_labour_cost": 0.0, "total_parts_cost": 0.0, "downtime_hours": 0.0}
        m_cost = round(float(w["total_maint_cost"] or 0), 2)
        dt_hrs = round(float(w["downtime_hours"] or 0), 1)
        wo_cnt = int(w["wo_count"] or 0)
        if m_cost <= 0 and odo_km <= 0 and wo_cnt <= 0:
            continue
        cost_per_km = round(m_cost / odo_km, 2) if (odo_km > 0 and m_cost > 0) else 0.0
        avg_spd = round(odo_km / eng_hrs, 1) if (eng_hrs > 0 and odo_km > 0) else None
        idle_risk = "High Idle" if (avg_spd is not None and avg_spd < 12.0 and eng_hrs > 20) else ("Cost Outlier" if cost_per_km > 15.0 else "Optimal")
        if idle_risk != "Optimal":
            outliers += 1
        tot_maint += m_cost
        tot_km += odo_km
        tot_downtime += dt_hrs
        items.append({
            "vehicle_id": vid,
            "vehicle_name": v.get("name") or f"Vehicle {vid}",
            "category": v.get("category") or "Standard",
            "odometer_km": odo_km,
            "engine_hours": eng_hrs,
            "work_orders": wo_cnt,
            "maint_cost": m_cost,
            "labour_cost": round(float(w["total_labour_cost"] or 0), 2),
            "parts_cost": round(float(w["total_parts_cost"] or 0), 2),
            "cost_per_km": cost_per_km,
            "downtime_hours": dt_hrs,
            "status_flag": idle_risk,
        })

    items.sort(key=lambda x: (-x["maint_cost"], -x["cost_per_km"], -x["odometer_km"]))
    avg_cpk = round(tot_maint / tot_km, 2) if (tot_km > 0 and tot_maint > 0) else 0.0
    return {
        "items": items[:100],
        "summary": {
            "tracked_vehicles": len(items),
            "total_maint_cost": round(tot_maint, 2),
            "total_fleet_km": round(tot_km, 1),
            "avg_cost_per_km": avg_cpk,
            "total_downtime_hours": round(tot_downtime, 1),
            "anomaly_count": outliers,
        },
    }


@planner_router.get("/vehicle-profile/{device_id}")
async def get_unified_vehicle_profile(device_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh = next((v for v in vehicles if int(v.get("id") or 0) == device_id), None)
    attrs = (veh or {}).get("attributes") or {}
    odo_km = round(float(attrs.get("totalDistance", 0) or 0) / 1000.0, 1)
    eng_hrs = round(float(attrs.get("hours", 0) or 0) / 3600000.0, 1)

    plan = (await db.execute(text("""
        SELECT p.id, p.name AS plan_name, p.is_active, t.name AS template_name
        FROM planner_vehicle_plans p
        LEFT JOIN planner_templates t ON t.id = p.template_id
        WHERE p.device_id = :did ORDER BY p.id DESC LIMIT 1
    """), {"did": device_id})).mappings().first()

    due = await _compute_vehicle_due(db, device_id, odo_km, eng_hrs)
    last_log = (await db.execute(text("""
        SELECT service_type, service_date, service_value, engine_hours, cost, workshop_name
        FROM maintenance_logs WHERE vehicle_id = :did ORDER BY id DESC LIMIT 1
    """), {"did": device_id})).mappings().first()

    wo_stats = (await db.execute(text("""
        SELECT COUNT(id) AS total_wos,
               SUM(CASE WHEN status NOT IN ('Completed','Cancelled') THEN 1 ELSE 0 END) AS open_wos,
               SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS done_wos,
               COALESCE(SUM(total_cost), 0) AS total_cost
        FROM work_orders WHERE vehicle_id = :did
    """), {"did": device_id})).mappings().first()

    dtc_open = (await db.execute(text("SELECT COUNT(id) FROM vehicle_fault_alerts WHERE device_id = :did AND status = 'open'"), {"did": device_id})).scalar() or 0

    drv = (await db.execute(text("""
        SELECT d.id, d.name, d.phone,
               s.safety_score, s.risk_tier, s.overspeed_count, s.hard_braking_count, s.hard_accel_count, s.hard_cornering_count, s.coaching_tip
        FROM business.driver_vehicle_assignment dva
        JOIN business.driver d ON d.id = dva.driver_id
        LEFT JOIN driver_safety_scores s ON s.driver_id = d.id AND s.window_days = 30
        WHERE dva.vehicle_id = :did AND (dva.unassigned_at IS NULL OR LOWER(COALESCE(dva.status,'')) = 'active')
        ORDER BY dva.id DESC LIMIT 1
    """), {"did": device_id})).mappings().first()

    insp = (await db.execute(text("""
        SELECT 'DVIR-' || id AS code, inspection_type AS type, status, created_at
        FROM dvirs WHERE vehicle_id = :did
        UNION ALL
        SELECT 'INS-' || id AS code, inspection_type AS type, status, created_at
        FROM inspections WHERE vehicle_id = :did
        ORDER BY created_at DESC LIMIT 1
    """), {"did": device_id})).mappings().first()

    if not drv:
        import json as _json
        evs = (await db.execute(text("SELECT type, attributes FROM public.tc_events WHERE deviceid = :did AND eventtime >= NOW() - INTERVAL '30 days'"), {"did": device_id})).mappings().all()
        os_c = hb_c = ha_c = hc_c = 0
        for e in evs:
            raw = e["attributes"]
            try:
                at = raw if isinstance(raw, dict) else (_json.loads(raw) if raw else {})
            except Exception:
                at = {}
            tg = f"{e['type'] or ''} {at.get('alarm') or ''}".lower()
            if "overspeed" in tg: os_c += 1
            elif "hardbraking" in tg or "braking" in tg: hb_c += 1
            elif "hardacceleration" in tg or "acceleration" in tg: ha_c += 1
            elif "hardcornering" in tg or "cornering" in tg: hc_c += 1
        sc = max(0, min(100, int(round(100.0 - (os_c * 3.0 + hb_c * 2.5 + ha_c * 1.5 + hc_c * 2.0)))))
        tr = "Elite" if sc >= 90 else ("Good" if sc >= 75 else "Needs Coaching")
        drv = {"name": "Unassigned (Vehicle Telemetry)", "safety_score": sc, "risk_tier": tr, "overspeed_count": os_c, "hard_braking_count": hb_c, "hard_accel_count": ha_c, "hard_cornering_count": hc_c, "coaching_tip": _build_coaching_tip(os_c, hb_c, ha_c, hc_c, 0)}

    m_cost = round(float((wo_stats or {}).get("total_cost") or 0), 2)
    cpk = round(m_cost / odo_km, 2) if (odo_km > 0 and m_cost > 0) else 0.0

    return {
        "device_id": device_id,
        "odometer_km": odo_km,
        "engine_hours": eng_hrs,
        "planner": {
            "has_plan": bool(plan),
            "plan_name": (plan or {}).get("plan_name"),
            "template_name": (plan or {}).get("template_name"),
            "health_status": due.get("health_status", "healthy"),
            "next_service_km": due.get("next_service_km"),
            "next_service_days": due.get("next_service_days"),
            "last_service": dict(last_log) if last_log else None,
        },
        "workshop": {
            "total_wos": int((wo_stats or {}).get("total_wos") or 0),
            "open_wos": int((wo_stats or {}).get("open_wos") or 0),
            "completed_wos": int((wo_stats or {}).get("done_wos") or 0),
            "total_cost": m_cost,
            "cost_per_km": cpk,
            "open_dtc_faults": int(dtc_open),
        },
        "driver_safety": dict(drv) if drv else None,
        "latest_inspection": {**dict(insp), "created_at": _ser_dt(insp["created_at"])} if insp else None,
    }


async def sync_vins_from_traccar(db: AsyncSession) -> int:
    import json as _json
    rows = (await db.execute(text("""
        SELECT d.id AS device_id, d.name AS reg, p.attributes
        FROM public.tc_devices d
        JOIN public.tc_positions p ON p.id = d.positionid
        WHERE p.attributes ILIKE '%vin%'
    """))).mappings().all()
    synced = 0
    for r in rows:
        raw = r["attributes"]
        try:
            at = raw if isinstance(raw, dict) else (_json.loads(raw) if raw else {})
        except Exception:
            at = {}
        vin = str(at.get("vin") or at.get("VIN") or "").strip().upper()
        if len(vin) == 17:
            await db.execute(text("""
                INSERT INTO business.vehicle_registry (traccar_device_id, registration, vin)
                VALUES (:did, :reg, :vin)
                ON CONFLICT (registration) DO UPDATE SET
                    traccar_device_id = EXCLUDED.traccar_device_id,
                    vin = COALESCE(NULLIF(business.vehicle_registry.vin, ''), EXCLUDED.vin)
            """), {"did": r["device_id"], "reg": r["reg"], "vin": vin})
            synced += 1
    return synced


@planner_router.get("/planner/scheduler/calendar")
async def get_scheduler_calendar(year: int = Query(...), month: int = Query(...), db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): (v.get("name") or f"Vehicle {v.get('id')}") for v in vehicles}
    events = []
    wos = (await db.execute(text("SELECT vehicle_id, title, status, created_at FROM work_orders WHERE EXTRACT(YEAR FROM created_at) = :y AND EXTRACT(MONTH FROM created_at) = :m LIMIT 200"), {"y": year, "m": month})).mappings().all()
    for w in wos:
        if w["created_at"]:
            events.append({"day": w["created_at"].day, "vehicle_name": veh_map.get(int(w["vehicle_id"] or 0), f"Vehicle {w['vehicle_id']}"), "type_name": f"WO: {w['title'] or 'Service'} ({w['status']})", "is_overdue": w["status"] == "Pending"})
    logs = (await db.execute(text("SELECT device_id, service_type, service_date FROM maintenance_logs WHERE EXTRACT(YEAR FROM service_date) = :y AND EXTRACT(MONTH FROM service_date) = :m LIMIT 200"), {"y": year, "m": month})).mappings().all()
    for lg in logs:
        if lg["service_date"]:
            events.append({"day": lg["service_date"].day, "vehicle_name": veh_map.get(int(lg["device_id"] or 0), f"Vehicle {lg['device_id']}"), "type_name": f"Completed: {lg['service_type'] or 'Service'}", "is_overdue": False})
    return {"year": year, "month": month, "events": events}

@planner_router.get("/planner/scheduler/activity")
async def get_scheduler_activity(limit: int = Query(50, ge=1, le=200), db: AsyncSession = Depends(get_db)):
    await ensure_planner_tables(db)
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): (v.get("name") or f"Vehicle {v.get('id')}") for v in vehicles}
    activities = []
    for r in (await db.execute(text("SELECT entity_type, entity_id, field_name, old_value, new_value, created_at FROM planner_history ORDER BY id DESC LIMIT :lim"), {"lim": limit})).mappings().all():
        activities.append({"type": "rule_change", "title": "Planner Updated", "description": f"{r['entity_type']} #{r['entity_id']}: {r['field_name']} ({r['old_value'] or '-'} -> {r['new_value'] or '-'})", "timestamp": _ser_dt(r["created_at"])})
    for w in (await db.execute(text("SELECT id, vehicle_id, title, status, created_at FROM work_orders ORDER BY id DESC LIMIT :lim"), {"lim": limit})).mappings().all():
        activities.append({"type": "service", "title": f"WO-{w['id']}", "description": f"WO-{w['id']}: {w['title'] or 'Maintenance'} - {veh_map.get(int(w['vehicle_id'] or 0), f'Vehicle {w["vehicle_id"]}')} [{w['status']}]", "timestamp": _ser_dt(w["created_at"])})
    for l in (await db.execute(text("SELECT id, device_id, service_type, cost, service_date FROM maintenance_logs ORDER BY id DESC LIMIT :lim"), {"lim": limit})).mappings().all():
        activities.append({"type": "service", "title": "Service Completed", "description": f"Completed {l['service_type'] or 'Service'} for {veh_map.get(int(l['device_id'] or 0), f'Vehicle {l["device_id"]}')} (Rs {float(l['cost'] or 0):,.0f})", "timestamp": _ser_dt(l["service_date"])})
    activities.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
    return {"activities": activities[:limit]}


@planner_router.post("/planner/scheduler/send-to-workshop")
async def send_schedule_to_workshop(payload: dict, db: AsyncSession = Depends(get_db)):
    device_id = int(payload.get("device_id") or 0)
    type_name = str(payload.get("type_name") or "Preventive Service").strip()
    rule_name = str(payload.get("rule_name") or "").strip()
    priority = str(payload.get("priority") or "High").title()
    if not device_id:
        raise HTTPException(status_code=400, detail="device_id is required")
    title = f"PM: {type_name}" + (f" ({rule_name})" if rule_name else "")
    existing = (await db.execute(text("""
        SELECT id, status FROM work_orders
        WHERE vehicle_id = :did AND title = :ttl AND status NOT IN ('Completed', 'Cancelled')
        ORDER BY id DESC LIMIT 1
    """), {"did": device_id, "ttl": title})).mappings().first()
    if existing:
        return {"created": False, "work_order_id": existing["id"], "status": existing["status"], "message": f"Existing WO-{existing['id']} ({existing['status']}) already active."}
    res = await db.execute(text("""
        INSERT INTO work_orders (vehicle_id, type, status, priority, title, description)
        VALUES (:did, 'Preventive', 'Pending', :pri, :ttl, :desc) RETURNING id
    """), {"did": device_id, "pri": priority, "ttl": title, "desc": f"Dispatched from Maintenance Center schedule ({type_name})."})
    wo_id = res.scalar()
    await db.commit()
    return {"created": True, "work_order_id": wo_id, "status": "Pending", "message": f"Created traceable WO-{wo_id} in Workshop!"}


@planner_router.get("/history")
async def get_unified_service_history(limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    vehicles = await live_vehicles.list_live_vehicles(db, limit=5000)
    veh_map = {int(v.get("id") or 0): (v.get("name") or f"Vehicle {v.get('id')}") for v in vehicles}
    items = []
    logs = (await db.execute(text("SELECT id, device_id, service_type, service_value, engine_hours, cost, technician, notes, service_date FROM maintenance_logs ORDER BY id DESC LIMIT :lim"), {"lim": limit})).mappings().all()
    for l in logs:
        did = int(l["device_id"] or 0)
        items.append({
            "record_id": f"LOG-{l['id']}",
            "device_id": did,
            "vehicle_name": veh_map.get(did, f"Vehicle {did}"),
            "service_type": l["service_type"] or "Preventive Service",
            "odometer_km": round(float(l["service_value"] or 0), 1),
            "engine_hours": round(float(l["engine_hours"] or 0), 1),
            "cost": round(float(l["cost"] or 0), 2),
            "technician": l["technician"] or "Workshop Team",
            "status": "Completed",
            "service_date": _ser_dt(l["service_date"]),
        })
    wos = (await db.execute(text("SELECT id, vehicle_id, title, type, total_cost, workshop_name, created_at FROM work_orders WHERE status = 'Completed' ORDER BY id DESC LIMIT :lim"), {"lim": limit})).mappings().all()
    for w in wos:
        did = int(w["vehicle_id"] or 0)
        items.append({
            "record_id": f"WO-{w['id']}",
            "device_id": did,
            "vehicle_name": veh_map.get(did, f"Vehicle {did}"),
            "service_type": w["title"] or w["type"] or "Workshop Repair",
            "odometer_km": None,
            "engine_hours": None,
            "cost": round(float(w["total_cost"] or 0), 2),
            "technician": w["workshop_name"] or "Assigned Workshop",
            "status": "Verified & Closed",
            "service_date": _ser_dt(w["created_at"]),
        })
    items.sort(key=lambda x: x.get("service_date") or "", reverse=True)
    return {"items": items[:limit]}
