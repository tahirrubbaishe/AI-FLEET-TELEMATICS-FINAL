"""Contracts for the admin vehicle endpoints (Phase C3)."""

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator


class VehicleRegistryRequest(BaseModel):
    registration: str = Field(min_length=1, max_length=50)
    vin: str | None = Field(default=None, max_length=50)
    make: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=100)
    year: int | None = Field(default=None, ge=1900, le=2100)
    vehicle_type: str | None = Field(default=None, max_length=50)
    tonnage: Decimal | None = None
    fuel_type: str | None = Field(default=None, max_length=30)

    @field_validator("registration")
    @classmethod
    def _registration_is_not_blank(cls, value: str) -> str:
        # `min_length=1` measured the spaces, so "  " reached the table as a nameless row that no
        # driver can be assigned to. The registry keys on this value, so it must survive a strip.
        stripped = value.strip()
        if not stripped:
            raise ValueError("registration must contain more than whitespace")
        return stripped


class VehicleRegistryResponse(BaseModel):
    vehicle_id: int
    registration: str
    created: bool


class VehicleAssignRequest(BaseModel):
    driver_id: int
    registration: str = Field(min_length=1, max_length=50)
    assigned_by: int = 1


class VehicleAssignResponse(BaseModel):
    assignment_id: int
    status: str
    vehicle_id: int
    driver_id: int
    ended_previous: int


class DriverDeleteResponse(BaseModel):
    status: str
    driver_id: int
