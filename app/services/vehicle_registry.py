"""Vehicle registry and driver-vehicle assignment logic shared by the admin API and
the admin portal routes.

`LookupError` carries the message the routers turn into a 404, so this module stays free of
HTTP concerns and can be unit-tested against a session without a test client.
"""

from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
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
