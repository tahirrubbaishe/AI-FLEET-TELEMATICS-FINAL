"""ORM mapping of `business.driver`, column-for-column against the Phase B DDL.

Verified against the live catalog on 2026-10-24: id BIGINT GENERATED **BY DEFAULT** AS
IDENTITY (`pg_attribute.attidentity = 'a'`), traccar_user_id/traccar_device_id are plain
INTEGER (not BIGINT), and UNIQUE constraints exist on email, device_uniqueid,
traccar_user_id and traccar_device_id.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Identity, Integer, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Driver(Base):
    __tablename__ = "driver"
    __table_args__ = {"schema": "business"}

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(30))
    traccar_user_id: Mapped[int | None] = mapped_column(Integer)
    traccar_device_id: Mapped[int | None] = mapped_column(Integer)
    device_uniqueid: Mapped[str | None] = mapped_column(String(128))
    device_uniqueid_source: Mapped[str | None] = mapped_column(
        String(20), server_default="hardware_imei"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
