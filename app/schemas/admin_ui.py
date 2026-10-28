"""Contracts for the admin portal routes (Phase C6)."""

from pydantic import BaseModel


class PortalAssignRequest(BaseModel):
    vehicle_id: int


class PortalAssignAllRequest(BaseModel):
    driver_id: int
    vehicle_id: int


class PortalLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str = "ADMIN"
    name: str = "Administrator"


class PortalUnassignResponse(BaseModel):
    status: str = "unassigned"
    driver_id: int
    closed_assignments: int


class PortalAlertsMarkReadRequest(BaseModel):
    """`{alert_ids: [..]}` when one row is opened, `{all: true}` for the mark-all button."""

    alert_ids: list[int] | None = None
    all: bool = False


class PortalAlertActionRequest(BaseModel):
    """The body the C13 brief specifies for `POST /alerts/acknowledge` and `/alerts/dismiss`."""

    alert_id: int
