"""Vehicles, status, capabilities, commands and diagnostics."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..security.sessions import AppSession
from .deps import csrf_session, current_session, limit

router = APIRouter(prefix="/api")


class SelectBody(BaseModel):
    vehicle_id: str = Field(min_length=1, max_length=64)


class CommandBody(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    params: dict[str, Any] | None = None
    confirmed: bool = False


def _api_limit(request: Request, s: AppSession) -> None:
    limit(request, "api_session", s.id)


@router.get("/vehicles")
async def vehicles(request: Request, refresh: bool = False) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    svc = request.app.state.gac
    svc._require_signed_in(s)
    if refresh or not s.vehicles:
        async with s.lock:
            return {"vehicles": await svc.load_vehicles(s)}
    return {"vehicles": svc.vehicle_list(s)}


@router.post("/vehicles/select")
async def select(body: SelectBody, request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    _api_limit(request, s)
    async with s.lock:
        return {"vehicle": await request.app.state.gac.select_vehicle(s, body.vehicle_id)}


@router.get("/vehicle/status")
async def status(request: Request, refresh: bool = False) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.status(s, refresh=refresh)


@router.get("/vehicle/capabilities")
async def capabilities(request: Request) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.capabilities(s)


@router.get("/vehicle/raw")
async def raw_status(request: Request) -> dict:
    """Read-only probe: the car's whole status report, sanitized on the server."""
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.raw_status(s)


@router.get("/vehicle/raw/capabilities")
async def raw_capabilities(request: Request) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.raw_capabilities(s)


@router.get("/vehicle/alerts")
async def alerts(request: Request) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.alerts(s)


@router.get("/vehicle/departure-plans")
async def departure_plans(request: Request) -> dict:
    """Read-only: the departure plans saved in the GAC app."""
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.departure_plans(s)


@router.get("/vehicle/features")
async def features(request: Request, profile: str | None = None) -> dict:
    """Vehicle profile, detection and the capability registry (read-only)."""
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.features(s, (profile or "")[:40] or None)


@router.post("/vehicle/commands")
async def run_command(body: CommandBody, request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    _api_limit(request, s)
    limit(request, "command_session", s.id)
    return await request.app.state.gac.run_command(s, body.action, body.params, body.confirmed)


@router.get("/vehicle/commands/{command_id}")
async def command_result(command_id: str, request: Request) -> dict:
    s = current_session(request)
    _api_limit(request, s)
    async with s.lock:
        return await request.app.state.gac.command_result(s, command_id[:64])


@router.get("/diagnostics")
async def diagnostics(request: Request) -> dict:
    s = current_session(request)
    return request.app.state.gac.diagnostics(s)


@router.post("/reconnect")
async def reconnect(request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    """Manual reconnect: clear the last error and read the status again (within the poll limits)."""
    _api_limit(request, s)
    svc = request.app.state.gac
    s.last_error = None
    async with s.lock:
        result = await svc.status(s, refresh=True)
    return {"status": result, "diagnostics": svc.diagnostics(s)}
