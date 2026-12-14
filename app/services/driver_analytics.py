"""Driver Intelligence analytics for the portal's driver tab (Phase C11)."""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.analytics_summary import DISTANCE_PATTERN
from app.services.live_vehicles import KARACHI

log = logging.getLogger(__name__)

DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 3650
SEARCH_LIMIT = 80
LEADERBOARD_LIMIT = 50

GRACE_BRAKING = 2
PENALTY_BRAKING = 4
PENALTY_ACCELERATION = 3
PENALTY_CORNERING = 4

IDLE_MINUTES_PER_POINT = 30
IDLE_PENALTY_CAP = 20

HARD_BRAKING = '%"alarm":"hardBraking"%'
HARD_ACCELERATION = '%"alarm":"hardAcceleration"%'
HARD_CORNERING = '%"alarm":"hardCornering"%'
OVERSPEED = '%"alarm":"overspeed"%'

SCORE_SQL = (
    "greatest(0, 100 - (greatest(0, brake - {grace}) * {brake} "
    "+ accel * {accel} + corner * {corner}))"
).format(grace=GRACE_BRAKING, brake=PENALTY_BRAKING,
         accel=PENALTY_ACCELERATION, corner=PENALTY_CORNERING)


def hard_score(braking: int, acceleration: int, cornering: int) -> int:
    penalised = (max(0, braking - GRACE_BRAKING) * PENALTY_BRAKING
                 + acceleration * PENALTY_ACCELERATION
                 + cornering * PENALTY_CORNERING)
    return max(0, 100 - penalised)


def eco_score(braking: int, acceleration: int, cornering: int, idle_minutes: float) -> int:
    base = hard_score(braking, acceleration, cornering)
    idle_penalty = min(IDLE_PENALTY_CAP,
                       int((idle_minutes or 0) // IDLE_MINUTES_PER_POINT))
    return max(0, base - idle_penalty)


def _window_start(days: int) -> datetime:
    if days <= 0:
        return datetime(2000, 1, 1)
    return (datetime.now(KARACHI) - timedelta(days=days)).replace(tzinfo=None)


# ---------------------------------------------------------------- search

SEARCH_TRACCAR_QUERY = text("""
    SELECT d.id, d.name, d.uniqueid, d.status
    FROM public.tc_devices d
    WHERE d.disabled = false
      AND (:query = ''
           OR d.name ILIKE '%' || :query || '%'
           OR d.uniqueid ILIKE '%' || :query || '%')
    ORDER BY d.name NULLS LAST, d.id
    LIMIT :limit
""")

SEARCH_REGISTRY_QUERY = text("""
    SELECT registration
    FROM business.vehicle_registry
    WHERE (:query = '' OR registration ILIKE '%' || :query || '%')
    ORDER BY registration
    LIMIT :limit
""")


def _search_row(device_id: Any, name: str, unique_id: str | None, status: str, source: str) -> dict:
    return {
        "id": device_id,
        "name": name,
        "uniqueId": unique_id,
        "status": status,
        "source": source,
    }


async def search_devices(db: AsyncSession, query: str, *, limit: int = SEARCH_LIMIT) -> list[dict]:
    term = (query or "").strip()
    rows = (await db.execute(
        SEARCH_TRACCAR_QUERY, {"query": term, "limit": limit}
    )).all()
    results = [
        _search_row(row.id, row.name or f"Device {row.id}", row.uniqueid,
                    (row.status or "unknown").strip() or "unknown", "traccar")
        for row in rows
    ]

    registry_rows = (await db.execute(
        SEARCH_REGISTRY_QUERY, {"query": term, "limit": limit}
    )).scalars().all()
    seen = {item["name"].lower() for item in results}
    results.extend(
        _search_row(None, registration, None, "unknown", "fleet")
        for registration in registry_rows
        if registration.lower() not in seen
    )

    log.info("[ADMIN_UI] driver search query_len=%s results=%s", len(term), len(results))
    return results


# ------------------------------------------------------------- aggregates

# FINAL FIX: Strictly uses business.vehicle_registry registration. 
# If null, it falls back to tc_devices.uniqueid (IMEI) which matches Management tab exactly.
DEVICE_AGGREGATE_QUERY = text(f"""
    WITH mapped AS (
        SELECT dr.id AS driver_id, 
               dr.name AS driver_name, 
               dr.traccar_device_id AS deviceid,
               coalesce(
                   nullif(btrim(vr.registration), ''),
                   nullif(btrim(td.uniqueid::text), ''),
                   'No Vehicle'
               ) AS vehicle_name
        FROM business.driver dr
        LEFT JOIN business.vehicle_registry vr ON vr.traccar_device_id = dr.traccar_device_id
        LEFT JOIN public.tc_devices td ON td.id = dr.traccar_device_id
    ),
    agg AS (
        SELECT m.driver_id, m.driver_name, m.deviceid, m.vehicle_name,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :braking) AS brake,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :acceleration) AS accel,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :cornering) AS corner,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :overspeed) AS overspeed,
               count(e.id) FILTER (WHERE e.type = 'deviceStopped') AS stops,
               count(e.id) FILTER (WHERE e.type = 'deviceMoving') AS moves,
               count(e.id) FILTER (
                   WHERE e.type = 'alarm'
                     AND (e.attributes LIKE :braking
                          OR e.attributes LIKE :acceleration
                          OR e.attributes LIKE :cornering
                          OR e.attributes LIKE :overspeed)
               ) AS total_events,
               max(e.eventtime) AS last_event
        FROM mapped m
        LEFT JOIN public.tc_events e ON e.deviceid = m.deviceid AND e.eventtime > :since
        GROUP BY m.driver_id, m.driver_name, m.deviceid, m.vehicle_name
    ),
    scored AS (
        SELECT agg.*, {SCORE_SQL} AS score
        FROM agg
    )
    SELECT * FROM scored
    ORDER BY score DESC, total_events DESC
""")


def _leaderboard_row(row: Any, rank: int) -> dict:
    return {
        "rank": rank,
        "name": row.driver_name or "Unassigned Driver",
        "vehicle": row.vehicle_name,
        "device_id": row.deviceid,
        "driver_id": row.driver_id,
        "score": int(row.score),
        "brake": int(row.brake),
        "accel": int(row.accel),
        "corner": int(row.corner),
        "overspeed": int(row.overspeed),
        "trips": int(row.stops),
        "total_events": int(row.total_events),
        "last_activity": _stamp(row.last_event),
    }



async def _compute_gps_driver_metrics(db: AsyncSession, days: int, target_device_id: int | None = None) -> list[dict]:
    since = _window_start(days)
    drv_rows = (await db.execute(text("SELECT dr.id AS driver_id, dr.name AS driver_name, dr.traccar_device_id AS deviceid, COALESCE(NULLIF(BTRIM(vr.registration),''), NULLIF(BTRIM(td.uniqueid::text),''), td.name, 'No Vehicle') AS vehicle_name FROM business.driver dr LEFT JOIN business.vehicle_registry vr ON vr.traccar_device_id = dr.traccar_device_id LEFT JOIN public.tc_devices td ON td.id = dr.traccar_device_id ORDER BY dr.id"))).mappings().all()
    items = [dict(r) for r in drv_rows if target_device_id is None or (r['deviceid'] is not None and int(r['deviceid']) == int(target_device_id))]
    known_dids = {int(r["deviceid"]) for r in items if r["deviceid"] is not None}
    extra_devs = (await db.execute(text("SELECT td.id AS deviceid, COALESCE(NULLIF(BTRIM(vr.registration),''), td.name, td.uniqueid::text) AS vehicle_name FROM public.tc_devices td LEFT JOIN business.vehicle_registry vr ON vr.traccar_device_id = td.id WHERE td.disabled = false AND td.lastupdate > :since ORDER BY td.lastupdate DESC LIMIT 30"), {"since": since})).mappings().all()
    for ed in extra_devs:
        if target_device_id is not None and int(ed['deviceid']) != int(target_device_id): continue
        if int(ed["deviceid"]) not in known_dids:
            items.append({"driver_id": None, "driver_name": f"Driver ({ed['vehicle_name']})", "deviceid": int(ed["deviceid"]), "vehicle_name": ed["vehicle_name"]})
    from app.core.admin_ui import get_scoped_device_ids
    raw_sids = get_scoped_device_ids()
    if raw_sids is not None:
        sids = set(raw_sids)
        items = [r for r in items if r["deviceid"] is not None and int(r["deviceid"]) in sids]
    dids = [int(r["deviceid"]) for r in items if r["deviceid"] is not None]
    pos_by_dev = {did: [] for did in dids}
    if dids:
        pos_rows = (await db.execute(text("SELECT p.deviceid, p.speed, p.course, p.fixtime FROM unnest(CAST(:dids AS int[])) AS u(did) CROSS JOIN LATERAL (SELECT deviceid, speed, course, fixtime FROM public.tc_positions WHERE deviceid = u.did AND fixtime > :since ORDER BY fixtime DESC LIMIT 1500) p ORDER BY p.deviceid, p.fixtime ASC"), {"dids": dids, "since": since})).fetchall()
        for did, spd, crs, ft in pos_rows:
            pos_by_dev[int(did)].append((float(spd or 0) * 1.852, float(crs or 0), ft))
    out = []
    for r in items:
        did = r["deviceid"]
        pts = pos_by_dev.get(int(did), []) if did is not None else []
        brk = acc = crn = ovs = trp = 0; idle_sec = 0.0; drive_sec = 0.0; dist_km = 0.0; moving = False; last_ft = None
        last_day = pts[-1][2].date() if pts else None; day_drive_sec = 0.0
        for i, (spd, crs, ft) in enumerate(pts):
            if spd > 100.0 and (i == 0 or pts[i-1][0] <= 100.0): ovs += 1
            if i > 0:
                pspd, pcrs, pft = pts[i-1]
                dt = max(1.0, (ft - pft).total_seconds())
                if 2.0 <= dt <= 15 and spd <= 160.0 and pspd <= 160.0:
                    if pspd - spd > 22.0: brk += 1
                    elif spd - pspd > 22.0: acc += 1
                    dc = abs(((crs - pcrs + 180) % 360) - 180)
                    if spd > 25.0 and dc > 45.0: crn += 1
                if dt <= 900:
                    if spd <= 2.5: idle_sec += dt
                    else:
                        drive_sec += dt; dist_km += ((spd + pspd) / 2.0) * (dt / 3600.0)
                        if last_day and ft.date() == last_day: day_drive_sec += dt
            if spd > 2.5 and not moving: moving = True; trp += 1
            elif spd <= 2.5: moving = False
            last_ft = ft
        idle_m = round(idle_sec / 60.0, 1); dist_km = round(dist_km, 1)
        idle_l = round((idle_m / 60.0) * 1.4, 2); fuel_l = round(dist_km * 0.11 + idle_l, 1)
        km_per_l = round(dist_km / fuel_l, 1) if fuel_l > 0 else 0.0
        idle_pkr = round(idle_l * 272.89)
        hos_hrs = round(day_drive_sec / 3600.0, 1); hos_rem = round(max(0.0, 10.0 - hos_hrs), 1)
        hos_st = "HOS Exceeded" if hos_hrs > 10.0 else ("Near Limit" if hos_hrs >= 8.0 else "Compliant")
        sc = eco_score(brk, acc, crn, idle_m)
        if ovs > 0: sc = max(0, sc - min(20, ovs * 2))
        tot_ev = brk + acc + crn + ovs
        out.append({"driver_id": r["driver_id"], "name": r["driver_name"] or "Unassigned Driver", "vehicle": r["vehicle_name"], "device_id": did, "score": int(sc), "brake": brk, "accel": acc, "corner": crn, "overspeed": ovs, "idle_minutes": idle_m, "trips": trp, "total_events": tot_ev, "distance_km": dist_km, "fuel_liters": fuel_l, "km_per_liter": km_per_l, "idle_cost_pkr": idle_pkr, "hos_hours": hos_hrs, "hos_remaining": hos_rem, "hos_status": hos_st, "last_activity": _stamp(last_ft)})
    out.sort(key=lambda x: (x["score"], x["distance_km"], -x["total_events"]), reverse=True)
    for idx, item in enumerate(out): item["rank"] = idx + 1
    return out

async def get_leaderboard(db: AsyncSession, *, days: int,
                          limit: int = LEADERBOARD_LIMIT) -> list[dict]:
    board = (await _compute_gps_driver_metrics(db, days))[:limit]
    log.info("[ADMIN_UI] driver leaderboard days=%s rows=%s", days, len(board))
    return board


def _aggregate_params(days: int) -> dict:
    return {
        "since": _window_start(days),
        "braking": HARD_BRAKING,
        "acceleration": HARD_ACCELERATION,
        "cornering": HARD_CORNERING,
        "overspeed": OVERSPEED,
    }


# ------------------------------------------------------------- fleet stats

DRIVER_POPULATION_QUERY = text("""
    SELECT count(*) AS total,
           count(*) FILTER (WHERE status = 'active') AS active,
           count(*) FILTER (WHERE traccar_device_id IS NOT NULL) AS mapped
    FROM business.driver
""")

DRIVER_SAFETY_QUERY = text(f"""
    WITH agg AS (
        SELECT deviceid,
               count(*) FILTER (WHERE (type = 'alarm' AND attributes LIKE :braking)
                                OR (type = 'alarm' AND attributes LIKE :acceleration)
                                OR (type = 'alarm' AND attributes LIKE :cornering)) AS hard_events
        FROM public.tc_events
        WHERE eventtime > :since
        GROUP BY deviceid
    )
    SELECT count(*) AS total,
           count(*) FILTER (WHERE coalesce(a.hard_events, 0) = 0) AS safe,
           count(*) FILTER (WHERE a.deviceid IS NULL) AS unmapped
    FROM business.driver d
    LEFT JOIN agg a ON a.deviceid = d.traccar_device_id
    WHERE d.status = 'active'
""")

FLEET_SCORE_QUERY = text(f"""
    WITH mapped AS (
        SELECT traccar_device_id AS deviceid
        FROM business.driver
        WHERE traccar_device_id IS NOT NULL
    ),
    agg AS (
        SELECT m.deviceid,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :braking) AS brake,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :acceleration) AS accel,
               count(e.id) FILTER (WHERE e.type = 'alarm' AND e.attributes LIKE :cornering) AS corner
        FROM mapped m
        LEFT JOIN public.tc_events e ON e.deviceid = m.deviceid AND e.eventtime > :since
        GROUP BY m.deviceid
    )
    SELECT count(*) AS devices,
           coalesce(avg({SCORE_SQL}), 100.0)::numeric(10,1) AS avg_score
    FROM agg
""")


async def get_summary_stats(db: AsyncSession, *, days: int = DEFAULT_WINDOW_DAYS) -> dict:
    population = (await db.execute(DRIVER_POPULATION_QUERY)).mappings().one()
    params = _aggregate_params(days)

    events = {"hard": 0, "braking": 0, "acceleration": 0, "cornering": 0,
              "overspeed": 0, "idle": 0, "vehicles": 0}
    safety = {"total": 0, "safe": 0}
    fleet = {"devices": 0, "avg_score": 0}
    try:
        totals = (await db.execute(text(f"""
            WITH mapped_devices AS (
                SELECT traccar_device_id AS deviceid
                FROM business.driver
                WHERE traccar_device_id IS NOT NULL
            )
            SELECT count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :braking) AS braking,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :acceleration)
                       AS acceleration,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :cornering)
                       AS cornering,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :overspeed)
                       AS overspeed,
                   count(*) FILTER (WHERE type = 'deviceStopped') AS idle,
                   count(*) FILTER (
                       WHERE type = 'alarm'
                         AND (attributes LIKE :braking
                              OR attributes LIKE :acceleration
                              OR attributes LIKE :cornering
                              OR attributes LIKE :overspeed)
                   ) AS hard,
                   count(DISTINCT deviceid) AS vehicles
            FROM public.tc_events
            WHERE eventtime > :since
              AND deviceid IN (SELECT deviceid FROM mapped_devices)
        """), params)).mappings().one()
        events = dict(totals)
        safety_row = (await db.execute(DRIVER_SAFETY_QUERY, params)).mappings().one()
        safety = dict(safety_row)
        fleet_row = (await db.execute(FLEET_SCORE_QUERY, params)).mappings().one()
        fleet = dict(fleet_row)
    except Exception as exc:
        log.warning("[ADMIN_UI] driver summary events unavailable: %s: %.200s",
                    type(exc).__name__, str(exc))

    gps_rows = await _compute_gps_driver_metrics(db, days)
    if gps_rows:
        events["braking"] = sum(r["brake"] for r in gps_rows)
        events["acceleration"] = sum(r["accel"] for r in gps_rows)
        events["cornering"] = sum(r["corner"] for r in gps_rows)
        events["overspeed"] = sum(r["overspeed"] for r in gps_rows)
        events["idle"] = int(sum(r["idle_minutes"] for r in gps_rows))
        events["hard"] = events["braking"] + events["acceleration"] + events["cornering"] + events["overspeed"]
        safety["safe"] = sum(1 for r in gps_rows if r["total_events"] == 0)
        fleet["avg_score"] = round(sum(r["score"] for r in gps_rows) / len(gps_rows), 1)
    total_drivers = int(population.total or 0)
    active_drivers = int(population.active or 0)

    payload = {
        "total_drivers": total_drivers,
        "total_driver_rows": total_drivers,
        "active_drivers": active_drivers,
        "mapped_vehicles": int(population.mapped or 0),
        "avg_eco_score": float(fleet.get("avg_score") or 0) if fleet.get("devices") else 100.0,
        "scored_vehicles": int(fleet.get("devices") or 0),
        "date_label": "all-time" if days <= 0 else f"{days}d",
        "total_events": int(events.get("hard") or 0),
        "total_events_30d": int(events.get("hard") or 0),
        "harsh_braking": int(events.get("braking") or 0),
        "harsh_braking_30d": int(events.get("braking") or 0),
        "harsh_accel": int(events.get("acceleration") or 0),
        "harsh_corner": int(events.get("cornering") or 0),
        "overspeed": int(events.get("overspeed") or 0),
        "idle": int(events.get("idle") or 0),
        "safe_drivers_count": int(safety.get("safe") or 0),
        "judged_drivers": int(safety.get("total") or 0),
        "vehicles_reporting": int(events.get("vehicles") or 0),
    }
    return payload


# ---------------------------------------------------------- one vehicle

DEVICE_QUERY = text("""
    SELECT d.id, d.name, d.uniqueid, d.status, d.lastupdate, d.category,
           p.latitude, p.longitude, p.speed, p.address,
           p.attributes AS position_attributes, p.servertime,
           coalesce(
               nullif(btrim(vr.registration), ''),
               nullif(btrim(d.uniqueid::text), ''),
               'No Vehicle'
           ) AS vehicle_name
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
    LEFT JOIN business.vehicle_registry vr ON vr.traccar_device_id = d.id
    WHERE d.id = :device_id AND d.disabled = false
""")

DEVICE_BY_NAME_QUERY = text("""
    SELECT d.id, d.name, d.uniqueid, d.status, d.lastupdate, d.category,
           p.latitude, p.longitude, p.speed, p.address,
           p.attributes AS position_attributes, p.servertime,
           coalesce(
               nullif(btrim(vr.registration), ''),
               nullif(btrim(d.uniqueid::text), ''),
               'No Vehicle'
           ) AS vehicle_name
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
    LEFT JOIN business.vehicle_registry vr ON vr.traccar_device_id = d.id
    WHERE lower(btrim(d.name)) = lower(btrim(:name)) AND d.disabled = false
    ORDER BY d.id
    LIMIT 1
""")

REGISTRY_BY_NAME_QUERY = text("""
    SELECT registration, make, model, year, fuel_type, status
    FROM business.vehicle_registry
    WHERE lower(btrim(registration)) = lower(btrim(:name))
    LIMIT 1
""")

DRIVER_BINDING_QUERY = text("""
    SELECT id, name, status
    FROM business.driver
    WHERE traccar_device_id = :device_id
    ORDER BY id
    LIMIT 1
""")

EVENTS_FOR_DEVICE_QUERY = text("""
    SELECT count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :braking) AS brake,
           count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :acceleration) AS accel,
           count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :cornering) AS corner,
           count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :overspeed) AS overspeed,
           count(*) FILTER (WHERE type = 'deviceStopped') AS stops,
           count(*) FILTER (WHERE type = 'deviceMoving') AS moves,
           max(eventtime) AS last_event
    FROM public.tc_events
    WHERE deviceid = :device_id AND eventtime > :since
""")

IDLE_QUERY = text("""
    WITH e AS (
        SELECT type, eventtime,
               lead(type) OVER (ORDER BY eventtime, id) AS next_type,
               lead(eventtime) OVER (ORDER BY eventtime, id) AS next_time
        FROM public.tc_events
        WHERE deviceid = :device_id
          AND type IN ('deviceStopped', 'deviceMoving')
          AND eventtime > :since
    )
    SELECT coalesce(sum(
        CASE WHEN type = 'deviceStopped' AND next_type = 'deviceMoving'
                  AND next_time - eventtime < interval '60 minutes'
             THEN extract(epoch FROM next_time - eventtime) / 60.0
             ELSE 0 END
    ), 0) AS idle_minutes
    FROM e
""")

ODOMETER_SQL = text(f"""
    SELECT (regexp_match(p.attributes, '{DISTANCE_PATTERN}'))[1]::numeric AS distance_m
    FROM public.tc_devices d
    JOIN public.tc_positions p ON p.id = d.positionid
    WHERE d.id = :device_id
""")

SOURCE_EXPLICIT = "driver_device_binding"
SOURCE_NONE = "unbound"


def _stamp(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=KARACHI)
    return value.isoformat() if isinstance(value, datetime) else value


def _no_data(device_id: Any, vehicle_name: str | None, message: str) -> dict:
    return {
        "device_id": device_id,
        "vehicle_name": vehicle_name,
        "error": message,
        "data_unavailable": True,
    }


def build_detail(device: dict, events: dict, idle_minutes: float, odometer_km: float | None,
                 driver: dict | None, *, days: int, source: str) -> dict:
    braking = int(events.get("brake") or 0)
    acceleration = int(events.get("accel") or 0)
    cornering = int(events.get("corner") or 0)
    overspeed = int(events.get("overspeed") or 0)
    stops = int(events.get("stops") or 0)
    score = eco_score(braking, acceleration, cornering, idle_minutes)
    if overspeed > 0: score = max(0, score - min(20, overspeed * 2))

    vehicle_name = device.get("vehicle_name") or f"Device {device['id']}"
    return {
        "device_id": device["id"],
        "source": source,
        "driver_id": driver["id"] if driver else "",
        "driver_name": driver["name"] if driver else vehicle_name,
        "driver_bound": driver is not None,
        "binding_source": SOURCE_EXPLICIT if driver else SOURCE_NONE,
        "vehicle_name": vehicle_name,
        "unique_id": device["uniqueid"],
        "auto_assigned": False,
        "eco_score": score,
        "last_activity": _stamp(events.get("last_event")),
        "window_days": days,
        "stats": {
            "harsh_braking": {
                "total": braking,
                "penalized": max(0, braking - GRACE_BRAKING),
                "grace_exempted": min(GRACE_BRAKING, braking),
            },
            "harsh_acceleration": acceleration,
            "harsh_cornering": cornering,
            "overspeed": overspeed,
            "trips": stops,
            "idle_minutes": round(float(idle_minutes or 0), 1),
            "idle_penalty": min(IDLE_PENALTY_CAP,
                                int((idle_minutes or 0) // IDLE_MINUTES_PER_POINT)),
        },
        "odometer_km": odometer_km,
        "distance_km": None,
        "distance_km_note": (
            "No window distance is derived: raw position steps and cumulative odometer both "
            "contain unreconciled jumps, so a per-window figure would be fabricated."
        ),
        "overspeed_count": overspeed,
        "trip_count": stops,
        "movement_event_count": int(events.get("moves") or 0),
        "position": {
            "latitude": device["latitude"],
            "longitude": device["longitude"],
            "speed": device["speed"],
            "address": device["address"],
            "fix_time": _stamp(device["servertime"]),
        },
        "device_lastupdate": _stamp(device["lastupdate"]),
    }


async def _registry_only_payload(registration: str, *, days: int) -> dict:
    return {
        "device_id": None,
        "source": "vehicle_registry",
        "driver_id": "",
        "driver_name": registration,
        "driver_bound": False,
        "binding_source": SOURCE_NONE,
        "vehicle_name": registration,
        "unique_id": None,
        "auto_assigned": False,
        "eco_score": 100,
        "last_activity": None,
        "window_days": days,
        "stats": {
            "harsh_braking": {"total": 0, "penalized": 0, "grace_exempted": 0},
            "harsh_acceleration": 0,
            "harsh_cornering": 0,
            "overspeed": 0,
            "trips": 0,
            "idle_minutes": 0,
            "idle_penalty": 0,
        },
        "odometer_km": None,
        "distance_km": None,
        "has_gps_history": False,
    }


async def _detail_for_device(db: AsyncSession, device: dict, *, days: int, source: str) -> dict:
    params = dict(_aggregate_params(days))
    params["device_id"] = device["id"]
    window = {"device_id": device["id"], "since": params["since"]}

    events: dict = {}
    idle_minutes = 0.0
    try:
        events = dict((await db.execute(
            EVENTS_FOR_DEVICE_QUERY, params
        )).mappings().one())
        idle_minutes = float((await db.execute(
            IDLE_QUERY, window
        )).scalar() or 0)
    except Exception as exc:
        log.warning("[ADMIN_UI] driver detail events unavailable device_id=%s %s: %.200s",
                    device["id"], type(exc).__name__, str(exc))

    odometer_km = None
    try:
        metres = (await db.execute(
            ODOMETER_SQL, {"device_id": device["id"]}
        )).scalar()
        odometer_km = round(float(metres) / 1000.0, 1) if metres is not None else None
    except Exception as exc:
        log.warning("[ADMIN_UI] odometer read failed device_id=%s %s",
                    device["id"], type(exc).__name__)

    gps_match = next((r for r in await _compute_gps_driver_metrics(db, days, target_device_id=int(device["id"])) if int(r.get("device_id") or 0) == int(device["id"])), None)
    if gps_match:
        events = {**events, "brake": gps_match["brake"], "accel": gps_match["accel"], "corner": gps_match["corner"], "overspeed": gps_match["overspeed"], "stops": gps_match["trips"], "last_event": gps_match["last_activity"] or events.get("last_event")}
        idle_minutes = float(gps_match["idle_minutes"])

    driver = (await db.execute(
        DRIVER_BINDING_QUERY, {"device_id": device["id"]}
    )).mappings().one_or_none()

    return build_detail(device, events, idle_minutes, odometer_km,
                        dict(driver) if driver else None, days=days, source=source)


async def get_driver_detail(db: AsyncSession, device_id: int, *,
                            days: int = DEFAULT_WINDOW_DAYS) -> dict:
    device = (await db.execute(
        DEVICE_QUERY, {"device_id": device_id}
    )).mappings().one_or_none()
    if device is None:
        return _no_data(device_id, None, "Device not found")
    return await _detail_for_device(db, dict(device), days=days, source="traccar")


async def get_driver_detail_by_name(db: AsyncSession, vehicle_name: str, *,
                                     days: int = DEFAULT_WINDOW_DAYS) -> dict:
    name = (vehicle_name or "").strip()
    if not name:
        return _no_data(None, vehicle_name, "No vehicle name given")

    device = (await db.execute(
        DEVICE_BY_NAME_QUERY, {"name": name}
    )).mappings().one_or_none()
    if device is not None:
        return await _detail_for_device(db, dict(device), days=days, source="traccar")

    registry = (await db.execute(
        REGISTRY_BY_NAME_QUERY, {"name": name}
    )).mappings().one_or_none()
    if registry is not None:
        return await _registry_only_payload(registry["registration"], days=days)

    return _no_data(None, vehicle_name, "No data for this vehicle")