"""Fleet KPI summary for the restored portal dashboard (Phase C8).

`GET /api/analytics/summary` is the endpoint whose absence kills the dashboard: `loadDashboardData()`
in `static/script.js` does `if (!summaryResp.ok) throw new Error(...)`, so with no route every KPI
card, the status donut and the insights bars stay at their empty state. The key set here comes from
that file's four call sites (1703, 4522, 7213, 7466) and from the original backend's
`AnalyticsService.get_analytics_summary`, not from invention.

Reads are SELECT-only. Three of the four sources are production Traccar storage (`public.tc_*`),
which this service must never write to; `business.driver` is the table this platform owns.
"""

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Reused rather than re-declared: `tc_devices.lastupdate` and `tc_events.eventtime` are
# `timestamp without time zone` holding the same Asia/Karachi wall clock that the live feed stamps.
from app.services.live_vehicles import KARACHI

log = logging.getLogger(__name__)

# The portal decides Online/Offline with `new Date(v.lastUpdate)` and a 10 minute cut-off, and calls
# a vehicle Moving above 2 knots (`getVehicleStatus`). Both numbers are therefore fixed by the
# client's own thresholds so the KPI cards cannot disagree with the vehicle grid beside them.
FRESH_MINUTES = 10
MOVING_KNOTS = 2.0
EVENT_WINDOW_HOURS = 24
RECENT_EVENT_LIMIT = 10

# Traccar writes `totalDistance` in metres as a Java double, and Java's Double.toString switches to
# scientific notation at 1e7 (10,000 km), which is where long-serving odometers live. A `[0-9.]+`
# capture silently read `1.8979518448699847E7` as 1.9 metres, so the exponent is part of the token.
# The same pattern is used by the tests through Python's `re`, so it stays inside the syntax the two
# engines share.
DISTANCE_PATTERN = r'"totalDistance":\s*([0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?)'

# One pass over the enabled devices with each device's last position joined by primary key.
# `totalDistance` lives inside the JSON text blob Traccar stores, so it is pulled out in SQL: the
# column is `character varying`, which means the jsonb `?`/`->>` operators are not available, and a
# cast would abort the whole statement on one malformed row. The captured token is by construction a
# numeric literal, so the cast below cannot fail.
FLEET_QUERY = text(
    """
    WITH fleet AS (
        SELECT COALESCE(d.lastupdate > now() AT TIME ZONE 'Asia/Karachi'
                                              - make_interval(mins => :fresh_minutes),
                        false) AS fresh,
               p.speed AS speed,
               (regexp_match(p.attributes, '""" + DISTANCE_PATTERN + """'))[1]::numeric
                   AS distance_m
        FROM public.tc_devices d
        LEFT JOIN public.tc_positions p ON p.id = d.positionid
        WHERE d.disabled = false
    )
    SELECT count(*) AS total,
           count(*) FILTER (WHERE fresh) AS online,
           count(*) FILTER (WHERE fresh AND speed > :moving_knots) AS moving,
           count(*) FILTER (WHERE fresh AND (speed IS NULL OR speed <= :moving_knots)) AS idle,
           count(*) FILTER (WHERE NOT fresh) AS offline,
           COALESCE(sum(distance_m), 0) AS total_distance_m
    FROM fleet
"""
)

# A device's elapsed time today is always under 24 hours, so one 24-hour window can carry both the
# security counts and the "completed today" trip count.
EVENT_QUERY = text("""
    SELECT count(*) FILTER (WHERE type IN ('tampering', 'removing', 'powerCut', 'jamming', 'tow', 'sos'))
       AS tamper,
           count(*) FILTER (WHERE type IN ('geofenceEnter', 'geofenceExit')) AS geofence,
           count(*) FILTER (WHERE type = 'deviceMoving') AS movement,
           count(*) FILTER (WHERE type = 'deviceOverspeed'
                            OR (type = 'alarm' AND attributes LIKE '%"alarm":"overspeed"%'))
       AS overspeed,
           count(*) FILTER (WHERE type = 'deviceStopped'
                            AND eventtime >= date_trunc('day', now() AT TIME ZONE 'Asia/Karachi'))
       AS completed_today
    FROM public.tc_events
    WHERE eventtime > now() AT TIME ZONE 'Asia/Karachi' - make_interval(hours => :window_hours)
""")

RECENT_EVENTS_QUERY = text("""
    SELECT e.id,
           e.type,
           e.eventtime,
           (regexp_match(e.attributes, '"alarm":"([^"]+)"'))[1] AS alarm,
           d.id AS device_id,
           d.name AS vehicle,
           d.uniqueid AS unique_id
    FROM public.tc_events e
    JOIN public.tc_devices d ON d.id = e.deviceid
    ORDER BY e.id DESC
    LIMIT :limit
""")

DRIVERS_QUERY = text("""
    SELECT count(*) AS total,
           count(*) FILTER (WHERE status = 'active') AS active
    FROM business.driver
""")


def _count(value: Any) -> int:
    """Coerce a SQL aggregate to the int the UI's counters and percentages divide by."""
    if value is None:
        return 0
    return int(value)


def _event_type(row: Any) -> str:
    """Map this server's alarm vocabulary onto the event ids the portal recognises.

    Traccar here records speed alerts as a generic `alarm` event carrying
    `attributes.alarm = 'overspeed'`, while the UI's alert list, its alert preferences and its
    eco-score all key on the canonical `deviceOverspeed` id. The alarm value is Traccar's own, so
    this names the event that really happened rather than inventing one.
    """
    if row.type == "alarm" and (row.alarm or "").lower() == "overspeed":
        return "deviceOverspeed"
    return row.type


def _event_time(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=KARACHI)
    return value


def event_to_payload(row: Any) -> dict:
    """One `tc_events` row in the shape `script.js` renders.

    The portal reads `e.type`, `e.vehicle`/`e.vehicleName`, `e.time`/`e.eventTime` and `e.id` (the
    id is what `checkNewAlerts()` de-duplicates against), so all are present; `eventTime` carries
    its offset for the same reason the live feed does.
    """
    stamp = _event_time(row.eventtime)
    return {
        "id": row.id,
        "type": _event_type(row),
        "vehicle": row.vehicle,
        "vehicleName": row.vehicle,
        "device_id": row.device_id,
        "unique_id": row.unique_id,
        "time": stamp.strftime("%Y-%m-%d %H:%M:%S") if isinstance(stamp, datetime) else "",
        "eventTime": stamp,
    }


def build_payload(
    fleet: Any, events: Any, drivers: Any, recent_rows: list[Any]
) -> dict:
    """Assemble the response from already-fetched aggregates.

    `kpis.stale`/`kpis.offline` and `kpis.idle` are kept apart deliberately. The original backend
    filed the offline count under `idle` and pinned `stale` to 0, so the portal's Offline card and
    the donut's offline slice could never show a number; here idle means "reporting, not moving".
    """
    total = _count(fleet.total)
    online = _count(fleet.online)
    moving = _count(fleet.moving)
    idle = _count(fleet.idle)
    offline = _count(fleet.offline)
    events = events or {}
    recent = [event_to_payload(row) for row in recent_rows]

    kpis = {
        "total": total,
        "active": online,
        "online": online,
        "moving": moving,
        "idle": idle,
        "stationary": idle,
        "stale": offline,
        "offline": offline,
        "overspeed": _count(events.get("overspeed")),
        "completedToday": _count(events.get("completed_today")),
        "totalDistanceKm": round(float(fleet.total_distance_m or 0) / 1000.0, 2),
    }

    return {
        "kpis": kpis,
        "securityStats": {
            "tamper": _count(events.get("tamper")),
            "geofence": _count(events.get("geofence")),
            "movement": _count(events.get("movement")),
        },
        "recent_events": recent,
        # The original response carried both spellings; the portal only reads the snake_case one.
        "recentEvents": recent,
        "total_vehicles": total,
        "active_vehicles": online,
        "total_drivers": _count(drivers.total),
        "active_drivers": _count(drivers.active),
        "generatedAt": (datetime.now(KARACHI)).replace(microsecond=0).isoformat(),
    }


async def get_summary(db: AsyncSession) -> dict:
    """Build the dashboard summary. The portal polls this every 15 seconds.

    `tc_events` is Traccar's own table on a shared production server and the read there is the only
    part whose cost is not bounded by the fleet size (it is an append-only history), so a failure or
    a permission problem there degrades the alert-derived numbers instead of taking the whole
    dashboard down. Vehicle and driver counts never degrade.
    """
    from app.core.admin_ui import get_scoped_device_ids
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        from types import SimpleNamespace
        fleet = SimpleNamespace(total=0, online=0, moving=0, idle=0, stopped=0, offline=0, total_distance_m=0)
        drivers = SimpleNamespace(total=0, active=0)
        return build_payload(fleet, None, drivers, [])

    if sids is not None:
        fq = text(FLEET_QUERY.text.replace("WHERE d.disabled = false", "WHERE d.disabled = false AND d.id = ANY(:sids)"))
        fleet = (await db.execute(fq, {"fresh_minutes": FRESH_MINUTES, "moving_knots": MOVING_KNOTS, "sids": sids})).one()
    else:
        fleet = (await db.execute(FLEET_QUERY, {"fresh_minutes": FRESH_MINUTES, "moving_knots": MOVING_KNOTS})).one()

    from app.core.admin_ui import get_scoped_device_ids
    _sids = get_scoped_device_ids()
    if _sids is None:
        drivers = (await db.execute(DRIVERS_QUERY)).one()
    elif not _sids:
        drivers = type("D", (), {"total": 0, "active": 0})()
    else:
        drivers = (await db.execute(text("SELECT count(*) AS total, count(*) FILTER (WHERE status = 'active') AS active FROM business.driver WHERE traccar_device_id = ANY(:sids)"), {"sids": list(_sids)})).one()

    try:
        _eq = EVENT_QUERY if sids is None else text(EVENT_QUERY.text + " AND deviceid = ANY(:sids)")
        _ep = {"window_hours": EVENT_WINDOW_HOURS} if sids is None else {"window_hours": EVENT_WINDOW_HOURS, "sids": list(sids)}
        events_row = (await db.execute(_eq, _ep)).one()
        events = dict(events_row._mapping)
        _rq = RECENT_EVENTS_QUERY if sids is None else text(RECENT_EVENTS_QUERY.text.replace("ORDER BY e.id DESC", "WHERE e.deviceid = ANY(:sids) ORDER BY e.id DESC"))
        _rp = {"limit": RECENT_EVENT_LIMIT} if sids is None else {"limit": RECENT_EVENT_LIMIT, "sids": list(sids)}
        recent_rows = list((await db.execute(_rq, _rp)).all())
    except Exception as exc:
        # Only the statement text and its threshold parameters reach this string; the queries carry
        # no credentials and no fleet identifiers, so the message is safe in the server log.
        log.warning("[ADMIN_UI] analytics event counts unavailable: %s: %.300s",
                    type(exc).__name__, str(exc))
        events = None
        recent_rows = []

    payload = build_payload(fleet, events, drivers, recent_rows)
    log.info(
        "[ADMIN_UI] analytics summary total=%s online=%s moving=%s events=%s",
        payload["kpis"]["total"],
        payload["kpis"]["active"],
        payload["kpis"]["moving"],
        len(payload["recent_events"]),
    )
    return payload
