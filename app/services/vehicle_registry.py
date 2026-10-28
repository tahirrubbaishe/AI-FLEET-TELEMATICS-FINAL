"""Vehicle registry and driver-vehicle assignment logic shared by the admin API and
the admin portal routes.

`LookupError` carries the message the routers turn into a 404, so this module stays free of
HTTP concerns and can be unit-tested against a session without a test client.

Phase C14 added the Traccar bridge: the portal lists Traccar's own device rows, and an assignment
sent as a `device_id` resolves through `business.vehicle_registry.traccar_device_id`, mirroring a
missing row first. Assignments stay registry-keyed either way, which is what keeps
`/api/v1/driver/profile` and the drivers table reading the same table.
"""

from datetime import datetime, timezone

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business import Driver
from app.models.business_vehicle import DriverVehicleAssignment, VehicleRegistry


def vehicle_json(vehicle: VehicleRegistry) -> dict:
    """Portal-shaped view of a registry row.

    `status` is the registry status (active/inactive), not GPS liveness; the portal reads
    online/offline here and falls back to a neutral dot for anything else, which is the
    truthful rendering until a positions feed exists.
    """
    registration = vehicle.registration
    return {
        "id": vehicle.id,
        "traccar_device_id": vehicle.traccar_device_id,
        "name": registration,
        "plate_number": registration,
        "registration": registration,
        "vin": vehicle.vin,
        "make": vehicle.make,
        "model": vehicle.model,
        "year": vehicle.year,
        "vehicle_type": vehicle.vehicle_type,
        "fuel_type": vehicle.fuel_type,
        "status": vehicle.status,
    }


def driver_json(driver: Driver, vehicles: list[dict]) -> dict:
    return {
        "id": driver.id,
        "name": driver.name or f"Driver {driver.id}",
        "email": driver.email,
        "status": driver.status,
        "vehicles": vehicles,
        # The assign modal keys off the singular `vehicle`, the table off `vehicles`.
        "vehicle": vehicles[0] if vehicles else None,
    }


async def upsert_vehicle(db: AsyncSession, *, registration: str, **fields) -> tuple[int, bool]:
    """Insert a registry row, or report the existing one when the registration is taken.

    ON CONFLICT DO NOTHING returns no row, so the winner's id is looked up and the transaction
    is rolled back; nothing is overwritten.
    """
    statement = (
        pg_insert(VehicleRegistry)
        .values(registration=registration, **fields)
        .on_conflict_do_nothing(index_elements=["registration"])
        .returning(VehicleRegistry.id)
    )
    inserted = (await db.execute(statement)).scalar_one_or_none()
    if inserted is not None:
        await db.commit()
        return inserted, True

    existing_id = (await db.execute(
        select(VehicleRegistry.id).where(VehicleRegistry.registration == registration)
    )).scalar_one_or_none()
    await db.rollback()
    if existing_id is None:
        raise LookupError("Vehicle row disappeared unexpectedly")
    return existing_id, False


async def get_vehicle_by_registration(
    db: AsyncSession, registration: str
) -> VehicleRegistry | None:
    return (await db.execute(
        select(VehicleRegistry).where(VehicleRegistry.registration == registration)
    )).scalar_one_or_none()


async def get_vehicle_by_id(db: AsyncSession, vehicle_id: int) -> VehicleRegistry | None:
    return await db.get(VehicleRegistry, vehicle_id)


async def get_vehicle_by_device(db: AsyncSession, device_id: int) -> VehicleRegistry | None:
    """The registry row that carries this Traccar device id, if one has been mirrored yet."""
    return (await db.execute(
        select(VehicleRegistry).where(VehicleRegistry.traccar_device_id == device_id)
    )).scalar_one_or_none()


# ------------------------------------------------------------- Phase C14: Traccar-primary list

# The modal's key set is Traccar's own device rows, decorated with whatever the registry already
# mirrors. `disabled = false` and the freshness ordering match `live_vehicles.LIVE_QUERY` so the
# picker shows the fleet the map shows. Registry rows that have no device (a hand-added vehicle)
# are still listed, because dropping them would make rows the portal created unassignable.
AVAILABLE_QUERY = text("""
    SELECT d.id AS device_id,
           d.name,
           d.uniqueid,
           d.status,
           r.id AS vehicle_id,
           r.status AS registry_status
    FROM public.tc_devices d
    LEFT JOIN business.vehicle_registry r ON r.traccar_device_id = d.id
    WHERE d.disabled = false
    ORDER BY d.lastupdate DESC NULLS LAST, d.id
    LIMIT :limit
""")

REGISTRY_ONLY_QUERY = text("""
    SELECT id, registration, status
    FROM business.vehicle_registry
    WHERE traccar_device_id IS NULL
    ORDER BY registration
""")

UNMIRRORED_DEVICE_QUERY = text("""
    SELECT d.name, d.uniqueid
    FROM public.tc_devices d
    WHERE d.id = :device_id
""")


def _device_item(row, assigned_name: str | None) -> dict:
    """One device row in the shape `static/script.js` renders.

    `device_id` is the identifier the assign path takes for these rows; `id` stays the *local*
    registry id and is null when the device has never been assigned from here, because registry
    ids and Traccar device ids are two sequences that genuinely overlap on this fleet.
    """
    name = row.name or f"Device {row.device_id}"
    return {
        "device_id": row.device_id,
        "vehicle_id": row.vehicle_id,
        "id": row.vehicle_id,
        "name": name,
        "plate_number": name,
        "uniqueid": row.uniqueid,
        # `status` is what the badge shows. Traccar's char column pads it, and the UI compares to
        # 'online', so it is trimmed here the same way the live feed does.
        "status": (row.status or "").strip() or "unknown",
        "registry_status": row.registry_status,
        "is_traccar_device": True,
        "is_mirrored": row.vehicle_id is not None,
        "assigned_driver_name": assigned_name,
    }


def _registry_only_item(row, assigned_name: str | None) -> dict:
    return {
        "device_id": None,
        "vehicle_id": row.id,
        "id": row.id,
        "name": row.registration,
        "plate_number": row.registration,
        "uniqueid": None,
        "status": row.status,
        "registry_status": row.status,
        "is_traccar_device": False,
        "is_mirrored": True,
        "assigned_driver_name": assigned_name,
    }


async def list_available_vehicles(db: AsyncSession, *, limit: int) -> dict:
    """Every assignable vehicle: Traccar's enabled devices, plus registry rows with no device."""
    rows = (await db.execute(AVAILABLE_QUERY, {"limit": limit})).all()

    # Only mirrored devices have a local row an assignment could point at, so the driver names are
    # looked up for those ids and nothing else.
    mirrored_ids = [row.vehicle_id for row in rows if row.vehicle_id is not None]
    orphans = (await db.execute(REGISTRY_ONLY_QUERY)).all()
    names = await assigned_driver_names(db, [*mirrored_ids, *[row.id for row in orphans]])

    items = [_device_item(row, names.get(row.vehicle_id)) for row in rows]
    items.extend(_registry_only_item(row, names.get(row.id)) for row in orphans)

    return {
        "items": items,
        "total": len(items),
        "returned": len(items),
        "traccar_devices": sum(1 for item in items if item["is_traccar_device"]),
        "registry_only": sum(1 for item in items if not item["is_traccar_device"]),
    }


async def mirror_traccar_device(
    db: AsyncSession, *, device_id: int
) -> tuple[int, str, bool]:
    """Return `(vehicle_id, registration, created)` for one Traccar device.

    Lookup by `traccar_device_id` first, so a device is never mirrored twice; when absent the
    device's own name becomes the registration and the local `id` is generated by the identity
    sequence. ON CONFLICT DO NOTHING on that unique column makes a concurrent double-assign safe:
    the loser re-reads the winner's row instead of inserting a second one.

    A registration collision is deliberately *not* resolved by updating the existing row. 30
    devices share a name across 10 groups, and a NULL-device row may be one the portal added by
    hand, so the mirror takes `"<name> #<device_id>"` when the bare name is already gone.
    """
    existing = await get_vehicle_by_device(db, device_id)
    if existing is not None:
        return existing.id, existing.registration, False

    device = (await db.execute(UNMIRRORED_DEVICE_QUERY, {"device_id": device_id})).first()
    if device is None:
        raise LookupError("Traccar device not found")

    name = device.name or f"Device {device_id}"
    candidate = name[:50]
    if await _registration_taken(db, candidate):
        candidate = f"{name[:42]} #{device_id}"
        if await _registration_taken(db, candidate):
            raise LookupError("Vehicle name already registered for another device")

    statement = (
        pg_insert(VehicleRegistry)
        .values(registration=candidate, traccar_device_id=device_id, status="active")
        .on_conflict_do_nothing(index_elements=["traccar_device_id"])
        .returning(VehicleRegistry.id)
    )
    # The conflict target is only the device column, so a concurrent mirror of a *different*
    # device that happens to want the same name still raises; UNIQUE(registration) is real and two
    # of these devices share it in 10 groups on live data.
    try:
        inserted_id = (await db.execute(statement)).scalar_one_or_none()
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise LookupError("Vehicle name already registered for another device") from None

    if inserted_id is None:
        winner = await get_vehicle_by_device(db, device_id)
        if winner is None:
            raise LookupError("Vehicle mirror disappeared unexpectedly")
        return winner.id, winner.registration, False

    return inserted_id, candidate, True


async def _registration_taken(db: AsyncSession, registration: str) -> bool:
    return (await db.execute(
        select(VehicleRegistry.id).where(VehicleRegistry.registration == registration).limit(1)
    )).scalar_one_or_none() is not None


async def assign_driver_vehicle_by_device(
    db: AsyncSession, *, driver_id: int, device_id: int, assigned_by: int | None
) -> dict:
    """Lazy mirror, then assign the local row, so the registry stays the assignment's source."""
    # Checked before the mirror so an unknown driver cannot leave registry rows behind.
    if await get_driver(db, driver_id) is None:
        raise LookupError("Driver not found")

    vehicle_id, registration, created = await mirror_traccar_device(db, device_id=device_id)
    result = await assign_driver_vehicle(
        db, driver_id=driver_id, vehicle_id=vehicle_id, assigned_by=assigned_by
    )
    result["device_id"] = device_id
    result["registration"] = registration
    result["mirrored"] = created
    return result


async def get_driver(db: AsyncSession, driver_id: int) -> Driver | None:
    return await db.get(Driver, driver_id)


async def assign_driver_vehicle(
    db: AsyncSession, *, driver_id: int, vehicle_id: int, assigned_by: int | None
) -> dict:
    """Point one active assignment at `vehicle_id` for `driver_id`, closing its previous ones."""
    vehicle = await get_vehicle_by_id(db, vehicle_id)
    if vehicle is None:
        raise LookupError("Vehicle not found")
    if await get_driver(db, driver_id) is None:
        raise LookupError("Driver not found")

    closed = await db.execute(
        update(DriverVehicleAssignment)
        .where(
            DriverVehicleAssignment.driver_id == driver_id,
            DriverVehicleAssignment.status == "active",
        )
        .values(status="inactive", unassigned_at=datetime.now(timezone.utc))
    )

    assignment = DriverVehicleAssignment(
        driver_id=driver_id, vehicle_id=vehicle_id, status="active", assigned_by=assigned_by
    )
    db.add(assignment)
    await db.commit()
    await db.refresh(assignment)

    total = (await db.execute(
        select(func.count())
        .select_from(DriverVehicleAssignment)
        .where(
            DriverVehicleAssignment.driver_id == driver_id,
            DriverVehicleAssignment.status == "active",
        )
    )).scalar_one()

    return {
        "assignment_id": assignment.id,
        "status": "assigned",
        "vehicle_id": vehicle_id,
        "driver_id": driver_id,
        "ended_previous": closed.rowcount,
        "total_vehicles": total,
    }


async def unassign_driver_vehicles(db: AsyncSession, *, driver_id: int) -> int:
    """Close every active assignment for the driver and report how many were closed."""
    result = await db.execute(
        update(DriverVehicleAssignment)
        .where(
            DriverVehicleAssignment.driver_id == driver_id,
            DriverVehicleAssignment.status == "active",
        )
        .values(status="inactive", unassigned_at=datetime.now(timezone.utc))
    )
    await db.commit()
    return result.rowcount


async def active_assignments_by_driver(
    db: AsyncSession, driver_ids: list[int]
) -> dict[int, list[dict]]:
    """One query for the whole page, so the driver list is not O(rows) round trips."""
    if not driver_ids:
        return {}
    rows = (await db.execute(
        select(DriverVehicleAssignment.driver_id, VehicleRegistry)
        .join(VehicleRegistry, VehicleRegistry.id == DriverVehicleAssignment.vehicle_id)
        .where(
            DriverVehicleAssignment.status == "active",
            DriverVehicleAssignment.driver_id.in_(driver_ids),
        )
        .order_by(DriverVehicleAssignment.assigned_at.desc())
    )).all()

    grouped: dict[int, list[dict]] = {}
    for driver_id, vehicle in rows:
        grouped.setdefault(driver_id, []).append(vehicle_json(vehicle))
    return grouped


async def assigned_driver_names(db: AsyncSession, vehicle_ids: list[int]) -> dict[int, str]:
    if not vehicle_ids:
        return {}
    rows = (await db.execute(
        select(DriverVehicleAssignment.vehicle_id, Driver.name, Driver.id)
        .join(Driver, Driver.id == DriverVehicleAssignment.driver_id)
        .where(
            DriverVehicleAssignment.status == "active",
            DriverVehicleAssignment.vehicle_id.in_(vehicle_ids),
        )
    )).all()
    return {vehicle_id: (name or f"Driver {driver_id}") for vehicle_id, name, driver_id in rows}


async def list_drivers(
    db: AsyncSession, *, page: int, page_size: int, search: str | None
) -> dict:
    filters = []
    if search:
        pattern = f"%{search}%"
        filters.append(or_(Driver.name.ilike(pattern), Driver.email.ilike(pattern)))

    total = (await db.execute(
        select(func.count()).select_from(Driver).where(*filters)
    )).scalar_one()

    drivers = (await db.execute(
        select(Driver).where(*filters).order_by(Driver.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()

    vehicles_by_driver = await active_assignments_by_driver(db, [d.id for d in drivers])
    items = [driver_json(d, vehicles_by_driver.get(d.id, [])) for d in drivers]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, -(-total // page_size)),
    }


async def list_vehicles(db: AsyncSession, *, limit: int) -> dict:
    vehicles = (await db.execute(
        select(VehicleRegistry).order_by(VehicleRegistry.registration).limit(limit)
    )).scalars().all()

    names = await assigned_driver_names(db, [v.id for v in vehicles])
    items = []
    for vehicle in vehicles:
        payload = vehicle_json(vehicle)
        payload["assigned_driver_name"] = names.get(vehicle.id)
        items.append(payload)

    total = (await db.execute(
        select(func.count()).select_from(VehicleRegistry)
    )).scalar_one()
    return {"items": items, "total": total, "returned": len(items)}
