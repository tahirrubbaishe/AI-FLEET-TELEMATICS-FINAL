"""Contracts for the driver-facing profile, shift and location endpoints (Phase C3/C4)."""

from datetime import datetime

from pydantic import BaseModel, Field


class ShiftStartResponse(BaseModel):
    shift_id: int
    shift_token: int
    started_at: datetime


class ShiftEndResponse(BaseModel):
    shift_id: int
    ended_at: datetime


class ShiftCurrentResponse(BaseModel):
    active: bool
    shift_id: int | None
    started_at: datetime | None


class LocationRequest(BaseModel):
    # Bounded so a malformed phone reading cannot become a bogus position at Traccar.
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    speed: float = Field(default=0, ge=0, le=1000)
    bearing: float = Field(default=0, ge=0, lt=360)


class LocationResponse(BaseModel):
    status: str
    device_uniqueid: str
    shift_id: int


class DriverProfileResponse(BaseModel):
    driver_id: int
    name: str
    email: str
    phone: str | None
    device_uniqueid: str
    status: str
    active_vehicle: str | None


class ShiftHistoryItem(BaseModel):
    id: int
    started_at: datetime
    ended_at: datetime | None
    status: str


class ShiftHistoryResponse(BaseModel):
    shifts: list[ShiftHistoryItem]
    total: int
