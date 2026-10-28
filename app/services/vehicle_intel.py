"""Single-vehicle intelligence for the portal's Vehicle Intel module (Phase C10).

`GET /api/v1/vehicles/{device_id}/intel` is what `loadVehicleIntel()` calls at
`static/script.js:5028`, so the key set here is that function's own reads (`d.vin`, `d.badge`,
`d.specs.*`, `d.odometer_km`, `d.profile_status`, `d.overspeed_count`, `d.fdb_data`,
`d.gps_summary`, `d.recent_alerts[]`, `d.depreciation`), not a hypothetical client. The id is
Traccar's device id because `openVehicleIntel()` passes `v.id` from the `/live` array.

Reads are SELECT-only. `public.tc_*` is production Traccar storage this service must never write
to; `business.vehicle_registry` is the table this platform owns.

No technical specification is invented. `business.vehicle_registry` is empty on this deployment and
a read-only scan of the enabled fleet's Traccar attribute blobs found no `vin`, `make`, `model` or
`year` key on any device, so those fields are served as nulls and the UI prints its own
"Insufficient technical data" and "N/A" states. The original backend derived them from an MD5 of the
device id; the C7 rule against that is kept here for the same reason.
"""

import logging
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.analytics_summary import (
    DISTANCE_PATTERN,
    _event_time,
    _event_type,
)
from app.services.live_vehicles import _attributes

log = logging.getLogger(__name__)

INTEL_EVENT_LIMIT = 10

# `totalDistance` is the one technical figure the fleet really carries: it is present in the current
# position attributes of every device that has a position at all, and it is what the C8 odometer
# already parses with the shared DISTANCE_PATTERN.
POSITION_QUERY = text(
    """
    SELECT d.id,
           d.name,
           d.uniqueid,
           d.status,
           d.lastupdate,
           d.category,
           p.latitude,
           p.longitude,
           p.speed,
           p.address,
           p.attributes AS position_attributes,
           (regexp_match(p.attributes, '""" + DISTANCE_PATTERN + """'))[1]::numeric
               AS distance_m
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
    WHERE d.id = :device_id AND d.disabled = false
"""
)

# `tc_events` is append-only history, so these are all-time per-vehicle record counts; the
# dashboard's 24-hour window would understate a single vehicle's own record.
EVENT_COUNTS_QUERY = text(
    """
    SELECT count(*) FILTER (WHERE type = 'deviceOverspeed'
                            OR (type = 'alarm' AND attributes LIKE '%"alarm":"overspeed"%'))
           AS overspeed
    FROM public.tc_events
    WHERE deviceid = :device_id
"""
)

RECENT_EVENTS_QUERY = text(
    """
    SELECT id, type, eventtime,
           (regexp_match(attributes, '"alarm":"([^"]+)"'))[1] AS alarm
    FROM public.tc_events
    WHERE deviceid = :device_id
    ORDER BY id DESC
    LIMIT :limit
"""
)

# The registry is keyed by registration number, so it can only enrich a device whose Traccar name is
# that registration. Case and padding differ between the two systems, hence btrim + lower.
REGISTRY_QUERY = text(
    """
    SELECT vin, make, model, year, fuel_type, status
    FROM business.vehicle_registry
    WHERE lower(btrim(registration)) = lower(btrim(:name))
    LIMIT 1
"""
)

SEVERITY_BY_TYPE = {
    "sos": "critical",
    "tampering": "critical",
    "removing": "critical",
    "powerCut": "critical",
    "jamming": "warning",
    "tow": "warning",
    "deviceOverspeed": "warning",
}

# The Intel panel's colour map only knows these three spellings; anything unlisted is informational,
# which is the truthful default for movement, ignition and geofence events.
DEFAULT_SEVERITY = "info"

# Human wording for Traccar's own event ids. Nothing here claims a fact the event row does not
# carry, and an id this server has never emitted falls back to the id itself.
EVENT_TITLES = {
    "sos": "SOS alarm",
    "tampering": "Device tampering",
    "removing": "Device removed",
    "powerCut": "Power cut",
    "jamming": "Signal jamming",
    "tow": "Tow detected",
    "deviceOverspeed": "Overspeed",
    "geofenceEnter": "Entered geofence",
    "geofenceExit": "Left geofence",
    "deviceMoving": "Vehicle moving",
    "deviceStopped": "Vehicle stopped",
    "ignitionOn": "Ignition on",
    "ignitionOff": "Ignition off",
    "driverChanged": "Driver changed",
    "alarm": "Alarm",
}


def _alert(row: Any) -> dict:
    """One `tc_events` row as the `{severity, title, time}` entry the panel renders."""
    event_type = _event_type(row)
    return {
        "id": row.id,
        "type": event_type,
        "severity": SEVERITY_BY_TYPE.get(event_type, DEFAULT_SEVERITY),
        "title": EVENT_TITLES.get(event_type, event_type.replace("_", " ")),
        "time": _event_time(row.eventtime),
    }


def build_payload(device: Mapping, counts: Mapping, recent_rows: list[Any],
                  registry: Mapping | None) -> dict:
    """Assemble the response from already-fetched rows."""
    enriched = registry is not None
    vin = registry["vin"] if enriched else None
    specs = {
        "make": registry["make"] if enriched else None,
        "model": registry["model"] if enriched else None,
        "year": registry["year"] if enriched else None,
        "engine": None,
        "fuel_type": registry["fuel_type"] if enriched else None,
        "category": device["category"],
    }
    # renderRichVinData() prints a field only when it holds a value, so empty keys are dropped
    # instead of being served as a fake 'N/A' specification.
    specs = {key: value for key, value in specs.items() if value is not None}

    return {
        # The header renders this object directly when the vehicle is not in the /live array
        # (script.js:5038), so the live feed's identity and state keys are repeated here.
        "id": device["id"],
        "name": device["name"],
        "uniqueId": device["uniqueid"],
        "status": (device["status"] or "").strip() or "unknown",
        "lastUpdate": _event_time(device["lastupdate"]),
        "latitude": device["latitude"],
        "longitude": device["longitude"],
        "speed": device["speed"] or 0,
        "address": device["address"],
        "attributes": _attributes(device["position_attributes"]),

        "vin": vin,
        "vin_source": "vehicle_registry" if vin else None,
        "badge": {"label": "Registry profile", "class": "primary"} if enriched else None,
        "is_incomplete": not enriched,
        "specs": specs,
        "odometer_km": round(float(device["distance_m"] or 0) / 1000.0, 1),
        "profile_status": "manual_enriched" if enriched else "no_profile",
        "overspeed_count": int(counts.get("overspeed") or 0),
        # Fuel-economy benchmarks and daily-km averages are this platform's own analytics figures
        # and no table here holds them per vehicle, so the UI's empty states are the truth.
        "fdb_data": {"benchmark_kmpl": None},
        "gps_summary": {"avg_daily_km": None},
        "recent_alerts": [_alert(row) for row in recent_rows],
        "depreciation": {"labels": [], "projected": [], "actual": []},
    }


async def get_intel(db: AsyncSession, device_id: int) -> dict | None:
    """Build one vehicle's intel payload; None when no enabled device carries that id."""
    device = (await db.execute(
        POSITION_QUERY, {"device_id": device_id}
    )).mappings().one_or_none()
    if device is None:
        return None

    registry = (await db.execute(
        REGISTRY_QUERY, {"name": device["name"] or ""}
    )).mappings().one_or_none()

    try:
        counts = dict((await db.execute(
            EVENT_COUNTS_QUERY, {"device_id": device_id}
        )).mappings().one())
        recent_rows = list((await db.execute(
            RECENT_EVENTS_QUERY, {"device_id": device_id, "limit": INTEL_EVENT_LIMIT}
        )).all())
    except Exception as exc:
        # Only statement text and the numeric device id reach this string; no credential or fleet
        # identifier is in it. A tc_events failure degrades the alert panel, not the whole page.
        log.warning("[ADMIN_UI] vehicle intel events unavailable device_id=%s %s: %.200s",
                    device_id, type(exc).__name__, str(exc))
        counts = {}
        recent_rows = []

    payload = build_payload(device, counts, recent_rows, registry)
    log.info("[ADMIN_UI] vehicle intel device_id=%s odometer_km=%s alerts=%s enriched=%s",
             device_id, payload["odometer_km"], len(payload["recent_alerts"]), registry is not None)
    return payload
