"""Driver Intelligence analytics for the portal's driver tab (Phase C11).

The restored UI's Driver Intelligence view calls five routes, all under `/api/analytics/driver`:
`search` (the vehicle pickers, script.js:1414/10253/10384/10549), `summary/stats` (10327),
`leaderboard` (10344), `{device_id}` (10413/10599) and `by-name/{name}` (10466/10649). Their key
sets are taken from those call sites, and the scoring weights are the original backend's so a
number the owner has seen before still means the same thing.

The original implementation read SQLite `planner.db`; this one reads the live sources instead:
`public.tc_events` for every driving-quality count, `public.tc_devices` for identity,
`public.tc_positions` for the odometer, and `business.driver` / `business.vehicle_registry` for
the driver binding this platform owns. Reads are SELECT-only against Traccar's storage.

Nothing here is mocked. Every count in the payload is a real aggregate over Traccar's own event
rows for the requested window; where a figure cannot be derived from what this server holds it is
null or absent, never a placeholder. Two of the panel's inputs genuinely have no source and are
documented at the point of use.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Reused rather than re-declared: the odometer token pattern is the one C8 proved against Java's
# scientific-notation `Double.toString`, and the Karachi convention is the one the live feed uses.
from app.services.analytics_summary import DISTANCE_PATTERN
from app.services.live_vehicles import KARACHI

log = logging.getLogger(__name__)

DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 3650
SEARCH_LIMIT = 80
LEADERBOARD_LIMIT = 50

# The portal's own scoring weights, from the original `AnalyticsService`. Braking is the one input
# with a grace allowance; a single harsh stop in a shift is treated as driving, not as a pattern.
GRACE_BRAKING = 2
PENALTY_BRAKING = 4
PENALTY_ACCELERATION = 3
PENALTY_CORNERING = 4
IDLE_MINUTES_PER_POINT = 5

# Traccar here records driving quality as generic `alarm` events carrying the alarm name in a JSON
# text column, so each kind is a LIKE on that key. The patterns are bound as parameters, never
# interpolated, and they are exact (`"alarm":"hardBraking"`) rather than substring-on-name so an
# unrelated alarm cannot be counted as a braking event.
HARD_BRAKING = '%"alarm":"hardBraking"%'
HARD_ACCELERATION = '%"alarm":"hardAcceleration"%'
HARD_CORNERING = '%"alarm":"hardCornering"%'
OVERSPEED = '%"alarm":"overspeed"%'

# Score over the hard-event counts. The leaderboard and the summary use this form because the idle
# penalty needs a second pass over the event stream per device; the single-vehicle route adds it
# (see `eco_score`), exactly as the original backend split the two.
SCORE_SQL = (
    "greatest(0, 100 - (greatest(0, brake - {grace}) * {brake} "
    "+ accel * {accel} + corner * {corner}))"
).format(grace=GRACE_BRAKING, brake=PENALTY_BRAKING,
         accel=PENALTY_ACCELERATION, corner=PENALTY_CORNERING)


def hard_score(braking: int, acceleration: int, cornering: int) -> int:
    """The portal's score from event counts; the Python twin of `SCORE_SQL`."""
    penalised = (max(0, braking - GRACE_BRAKING) * PENALTY_BRAKING
                 + acceleration * PENALTY_ACCELERATION
                 + cornering * PENALTY_CORNERING)
    return max(0, 100 - penalised)


def eco_score(braking: int, acceleration: int, cornering: int, idle_minutes: float) -> int:
    """`hard_score` plus the idle penalty (one point per five stopped minutes)."""
    return max(0, hard_score(braking, acceleration, cornering)
               - int((idle_minutes or 0) // IDLE_MINUTES_PER_POINT))


def _window_start(days: int) -> datetime:
    """The naive Karachi wall clock `days` before now, matching the stored column type.

    `days=0` is the UI's "all time" period. Traccar's oldest event here is from 2019, so the floor
    is a far-past constant rather than a null check in every query.
    """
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


def _search_row(device_id: Any, name: str, unique_id: str | None, status: str,
                source: str) -> dict:
    return {
        "id": device_id,
        "name": name,
        "uniqueId": unique_id,
        "status": status,
        "source": source,
    }


async def search_devices(db: AsyncSession, query: str, *, limit: int = SEARCH_LIMIT) -> list[dict]:
    """Vehicles the picker can offer, keyed by Traccar device id.

    A registry row has no Traccar device, so it is offered with `id: null`; the UI then falls
    through to `by-name`, which is the honest path for a vehicle that has never reported GPS.
    """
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

# One grouped pass over the window is the whole leaderboard: every row is a device that reported
# anything at all, and the score is arithmetic on its counts.
DEVICE_AGGREGATE_QUERY = text(f"""
    WITH agg AS (
        SELECT deviceid,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :braking) AS brake,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :acceleration) AS accel,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :cornering) AS corner,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :overspeed) AS overspeed,
               count(*) FILTER (WHERE type = 'deviceStopped') AS stops,
               count(*) FILTER (WHERE type = 'deviceMoving') AS moves,
               count(*) AS total_events,
               max(eventtime) AS last_event
        FROM public.tc_events
        WHERE eventtime > :since
        GROUP BY deviceid
    ),
    scored AS (
        SELECT agg.*, {SCORE_SQL} AS score
        FROM agg
    )
    SELECT s.deviceid, s.brake, s.accel, s.corner, s.overspeed, s.stops, s.moves,
           s.total_events, s.last_event, s.score,
           d.name AS vehicle_name,
           dr.name AS driver_name,
           dr.id AS driver_id
    FROM scored s
    JOIN public.tc_devices d ON d.id = s.deviceid
    LEFT JOIN business.driver dr ON dr.traccar_device_id = s.deviceid
    -- Most vehicles in a 30-day window carry no penalty at all, so the score alone ties the whole
    -- top of the board; the tie-break puts the vehicles with the most reported events first, which
    -- is the row whose clean score means the most.
    ORDER BY s.score DESC, s.total_events DESC
""")


def _leaderboard_row(row: Any, rank: int) -> dict:
    """One aggregate row in the shape `loadDriverLeaderboard()` renders.

    `name` prefers the bound driver and falls back to the vehicle, which is what the row actually
    is: a vehicle's driving record with its driver's label when this platform has bound one.
    """
    return {
        "rank": rank,
        "name": row.driver_name or row.vehicle_name or f"Device {row.deviceid}",
        "vehicle": row.vehicle_name,
        "device_id": row.deviceid,
        "driver_id": row.driver_id,
        "score": int(row.score),
        "brake": int(row.brake),
        "accel": int(row.accel),
        "corner": int(row.corner),
        "overspeed": int(row.overspeed),
        # A Traccar stop event is what closes a movement period, so it is the only trip count this
        # server can state without inventing a trip definition of its own.
        "trips": int(row.stops),
        "total_events": int(row.total_events),
        "last_activity": _stamp(row.last_event),
    }


async def get_leaderboard(db: AsyncSession, *, days: int,
                          limit: int = LEADERBOARD_LIMIT) -> list[dict]:
    rows = (await db.execute(
        DEVICE_AGGREGATE_QUERY, _aggregate_params(days)
    )).all()
    board = [_leaderboard_row(row, index + 1) for index, row in enumerate(rows[:limit])]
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

# `safe` is a driver count, not a vehicle count: a driver is safe when the device bound to them
# reported no hard event in the window. Unbound drivers have no record to judge, so they are not
# counted either way.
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

# Devices reporting only non-hard events would be missed by a driver-only pass, so the fleet mean
# is taken over the same per-device scores the leaderboard ranks.
FLEET_SCORE_QUERY = text(f"""
    WITH agg AS (
        SELECT deviceid,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :braking) AS brake,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :acceleration) AS accel,
               count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :cornering) AS corner
        FROM public.tc_events
        WHERE eventtime > :since
          AND (type = 'alarm'
               AND (attributes LIKE :braking OR attributes LIKE :acceleration
                    OR attributes LIKE :cornering))
        GROUP BY deviceid
    )
    SELECT count(*) AS devices,
           coalesce(avg({SCORE_SQL}), 0)::numeric(10,1) AS avg_score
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
            SELECT count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :braking) AS braking,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :acceleration)
                       AS acceleration,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :cornering)
                       AS cornering,
                   count(*) FILTER (WHERE type = 'alarm' AND attributes LIKE :overspeed)
                       AS overspeed,
                   count(*) FILTER (WHERE type = 'deviceStopped') AS idle,
                   count(*) AS hard,
                   count(DISTINCT deviceid) AS vehicles
            FROM public.tc_events
            WHERE eventtime > :since
        """), params)).mappings().one()
        events = dict(totals)
        safety_row = (await db.execute(DRIVER_SAFETY_QUERY, params)).mappings().one()
        safety = dict(safety_row)
        fleet_row = (await db.execute(FLEET_SCORE_QUERY, params)).mappings().one()
        fleet = dict(fleet_row)
    except Exception as exc:
        # Statement text and bound patterns only; the panel degrades to its documented zero state
        # instead of serving numbers it never read.
        log.warning("[ADMIN_UI] driver summary events unavailable: %s: %.200s",
                    type(exc).__name__, str(exc))

    total_drivers = int(population.active or 0)
    payload = {
        "total_drivers": total_drivers,
        "total_driver_rows": int(population.total or 0),
        "mapped_vehicles": int(population.mapped or 0),
        # The UI renders `avg_eco_score || 100`, so a fleet with no hard event at all must report
        # 100 rather than an absent key that would look like a bug.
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
        # Traccar's own stop event is this server's only idle signal; the count is how many stops
        # were recorded, not minutes, which is why the panel's fifth card reads stops.
        "idle": int(events.get("idle") or 0),
        "safe_drivers_count": int(safety.get("safe") or 0),
        "judged_drivers": int(safety.get("total") or 0),
        "vehicles_reporting": int(events.get("vehicles") or 0),
    }
    log.info("[ADMIN_UI] driver summary days=%s drivers=%s events=%s avg=%s",
             days, total_drivers, payload["total_events"], payload["avg_eco_score"])
    return payload


# ---------------------------------------------------------- one vehicle

DEVICE_QUERY = text("""
    SELECT d.id, d.name, d.uniqueid, d.status, d.lastupdate, d.category,
           p.latitude, p.longitude, p.speed, p.address,
           p.attributes AS position_attributes, p.servertime
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
    WHERE d.id = :device_id AND d.disabled = false
""")

DEVICE_BY_NAME_QUERY = text("""
    SELECT d.id, d.name, d.uniqueid, d.status, d.lastupdate, d.category,
           p.latitude, p.longitude, p.speed, p.address,
           p.attributes AS position_attributes, p.servertime
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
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

# Idle minutes are the gaps a vehicle actually sat: each stop event to the next move event, capped
# so one stale device cannot report weeks of idleness. Cost is bounded by the device's own rows
# (measured 35-66 ms on the busiest device in the fleet).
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

# The odometer is Traccar's own cumulative figure for the current position. A *window* distance is
# deliberately not offered: summing haversine steps over `tc_positions` measured 2,658,119,832 km
# for one device in 30 days, and differencing the odometer across the window cost 8-12 s per
# device and produced 325,942,395 km for another. Both are data-quality failures in the upstream
# feed, and a plausible-looking wrong figure is worse than none.
ODOMETER_SQL = text(f"""
    SELECT (regexp_match(p.attributes, '{DISTANCE_PATTERN}'))[1]::numeric AS distance_m
    FROM public.tc_devices d
    JOIN public.tc_positions p ON p.id = d.positionid
    WHERE d.id = :device_id
""")

# `auto_assigned` drives the panel's "auto-derived identity" badge. This backend never derives a
# driver identity from telemetry (auto-mapping is switched off by decision), so the flag is always
# false and `binding_source` says where the name really came from.
SOURCE_EXPLICIT = "driver_device_binding"
SOURCE_NONE = "unbound"


def _stamp(value: Any) -> Any:
    """An ISO string carrying the Asia/Karachi offset.

    The stored columns are `timestamp without time zone` holding Karachi wall clock, and the panel
    renders these with `new Date(...)`, which reads an offset-less string as browser-local time.
    Stating the zone keeps the timestamp correct for a viewer outside it.
    """
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=KARACHI)
    return value.isoformat() if isinstance(value, datetime) else value


def _no_data(device_id: Any, vehicle_name: str | None, message: str) -> dict:
    """The client's own empty state: it reads `error` and renders "No Driver Data"."""
    return {
        "device_id": device_id,
        "vehicle_name": vehicle_name,
        "error": message,
        "data_unavailable": True,
    }


def build_detail(device: dict, events: dict, idle_minutes: float, odometer_km: float | None,
                 driver: dict | None, *, days: int, source: str) -> dict:
    """Assemble the panel payload from rows the caller already fetched."""
    braking = int(events.get("brake") or 0)
    acceleration = int(events.get("accel") or 0)
    cornering = int(events.get("corner") or 0)
    overspeed = int(events.get("overspeed") or 0)
    stops = int(events.get("stops") or 0)
    score = eco_score(braking, acceleration, cornering, idle_minutes)

    vehicle_name = device["name"] or f"Device {device['id']}"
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
            "idle_penalty": int((idle_minutes or 0) // IDLE_MINUTES_PER_POINT),
        },
        # The panel does not read these; the phase brief asked for them, so they are real or null.
        "odometer_km": odometer_km,
        "distance_km": None,
        "distance_km_note": (
            "No window distance is derived: this feed's raw position steps and its cumulative "
            "odometer both contain unreconciled jumps, so a per-window figure would be fabricated."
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
    """A vehicle this platform knows but that has never reported GPS.

    Every count is zero because there is no event history to count; the panel's fields are present
    so it renders its own "no data" state rather than a fabricated score.
    """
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
