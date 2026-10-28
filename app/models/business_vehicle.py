"""ORM mapping of `business.vehicle_registry` and `business.driver_vehicle_assignment`.

Verified against the live catalog on 2026-10-24. Unlike `shift.driver_ref`, both assignment
columns are real **intra-schema** foreign keys (`driver_id -> business.driver.id`,
`vehicle_id -> business.vehicle_registry.id`); there is no FK to `public.tc_*`, which the
soft-reference-only rule requires. `registration` carries a UNIQUE constraint, which is what
the registry upsert relies on.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, Identity, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.business import Base


class VehicleRegistry(Base):
    __tablename__ = "vehicle_registry"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    registration: Mapped[str] = mapped_column(String(50), nullable=False)
    vin: Mapped[str | None] = mapped_column(String(50))
    make: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    year: Mapped[int | None] = mapped_column(Integer)
    vehicle_type: Mapped[str | None] = mapped_column(String(50))
    tonnage: Mapped[Decimal | None] = mapped_column(Numeric)
    fuel_type: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DriverVehicleAssignment(Base):
    __tablename__ = "driver_vehicle_assignment"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    driver_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    vehicle_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    unassigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_by: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    notes: Mapped[str | None] = mapped_column(Text)
