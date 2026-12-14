"""ORM mapping of the `business.job*` tables.

Verified against the live catalog on 2026-10-31:

* `business.job.id` is BIGINT GENERATED **ALWAYS** AS IDENTITY (`attidentity = 'a'`), and
  `job_number` is UNIQUE and NOT NULL.
* `device_uniqueid` is NOT NULL as well: a job is device-scoped, so it cannot exist without
  the GPS identity it will be dispatched to.
* `priority` is a SMALLINT, not the low/normal/high label the create form posts; the column
  default is 3.
* `notes` is JSONB and is where the create form's fields with no column of their own
  (title, pickup/delivery address and time) are stored rather than being dropped.
* The three child tables (`job_timeline`, `job_route`, `job_note`) each hold a plain FK to
  `job(id)` with **no** ON DELETE CASCADE, so a delete must clear them in the same
  transaction instead of relying on the database.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.business import Base


class Job(Base):
    __tablename__ = "job"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_number: Mapped[str] = mapped_column(String(40), nullable=False)
    device_ref: Mapped[int | None] = mapped_column(Integer)
    device_uniqueid: Mapped[str] = mapped_column(String(128), nullable=False)
    driver_ref: Mapped[int | None] = mapped_column(Integer)
    driver_uniqueid: Mapped[str | None] = mapped_column(String(128))
    shift_id: Mapped[int | None] = mapped_column(BigInteger)
    vehicle_registry_id: Mapped[int | None] = mapped_column(BigInteger)
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    priority: Mapped[int | None] = mapped_column(SmallInteger, server_default="3")
    description: Mapped[str | None] = mapped_column(Text)
    customer_name: Mapped[str | None] = mapped_column(String(200))
    customer_phone: Mapped[str | None] = mapped_column(String(30))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[int | None] = mapped_column(Integer)


class JobTimeline(Base):
    __tablename__ = "job_timeline"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("business.job.id"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    event_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobRoute(Base):
    __tablename__ = "job_route"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("business.job.id"), nullable=False
    )
    device_uniqueid: Mapped[str] = mapped_column(String(128), nullable=False)
    route_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobNote(Base):
    __tablename__ = "job_note"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("business.job.id"), nullable=False
    )
    note: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
