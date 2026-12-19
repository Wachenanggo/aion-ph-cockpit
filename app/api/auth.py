"""Sign-in: region + phone, slide puzzle, SMS code, logout."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .._vendor.gac_connect.const import REGIONS
from ..errors import AppError
from ..security.sessions import SESSION_COOKIE, VAULT_COOKIE, AppSession
from .deps import client_ip, csrf_session, current_session, limit

router = APIRouter(prefix="/api")

REGION_NAMES = {"PH": "Philippines", "TH": "Thailand", "SG": "Singapore", "MY": "Malaysia", "ID": "Indonesia",
                "AU": "Australia", "NZ": "New Zealand", "HK": "Hong Kong", "VN": "Vietnam", "KH": "Cambodia"}


class StartBody(BaseModel):
    region: str = Field(min_length=2, max_length=2)
    mobile: str = Field(min_length=4, max_length=32)
    acknowledge_session_conflict: bool


class PuzzleBody(BaseModel):
    x: int


class CodeBody(BaseModel):
    code: str = Field(min_length=4, max_length=8)


@router.get("/session")
async def session_info(request: Request) -> dict:
    s: AppSession = current_session(request)
    settings = request.app.state.settings
    svc = request.app.state.gac
    step = "signed_in" if s.signed_in else (
        "code" if s.pending and s.pending.sms_sent else "captcha" if s.pending else "start")
    return {
        "csrf": s.csrf,
        "step": step,
        "authenticated": s.signed_in,
        "vehicle_selected": s.selected is not None,
        "vehicles": svc.vehicle_list(s) if s.signed_in else [],
        "default_region": settings.region,
        "regions": [{"code": r, "name": REGION_NAMES.get(r, r), "calling_code": REGIONS[r]["tel"],
                     "confirmed_upstream": REGIONS[r]["supported"]} for r in settings.allowed_regions],
        "stay_signed_in_available": settings.persistence_enabled,
        "phone_allowlist_active": bool(settings.allowed_phones),
    }


@router.post("/auth/start")
async def auth_start(body: StartBody, request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    if body.acknowledge_session_conflict is not True:
        raise AppError(400, "acknowledgement_required",
                       "Please confirm you understand the official GAC app may be signed out.")
    limit(request, "auth_start_ip", client_ip(request))
    svc = request.app.state.gac
    region = body.region.upper()
    _, e164 = svc.normalize_phone(region, body.mobile)
    limit(request, "auth_start_phone", e164)
    async with s.lock:
        return await svc.start_login(s, region, body.mobile)


@router.post("/auth/puzzle")
async def auth_puzzle(body: PuzzleBody, request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    limit(request, "auth_captcha_session", s.id)
    async with s.lock:
        return await request.app.state.gac.submit_puzzle(s, body.x)


@router.post("/auth/puzzle/new")
async def auth_puzzle_new(request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    limit(request, "auth_captcha_session", s.id)
    async with s.lock:
        return await request.app.state.gac.new_puzzle(s)


@router.post("/auth/verify")
async def auth_verify(body: CodeBody, request: Request, s: AppSession = Depends(csrf_session)) -> dict:
    limit(request, "auth_verify_ip", client_ip(request))
    async with s.lock:
        return await request.app.state.gac.verify_code(s, body.code.strip())


@router.post("/auth/cancel")
async def auth_cancel(s: AppSession = Depends(csrf_session)) -> dict:
    s.pending = None
    if not s.signed_in:
        s.client = None
    return {"step": "signed_in" if s.signed_in else "start"}


@router.post("/auth/logout")
async def auth_logout(request: Request, response: Response, s: AppSession = Depends(csrf_session)) -> dict:
    request.app.state.sessions.destroy(s.id)
    request.state.app_session = None
    request.state.logged_out = True
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(VAULT_COOKIE, path="/")
    return {"step": "start", "message": "Signed out of this app. Your GAC account itself is unchanged."}
