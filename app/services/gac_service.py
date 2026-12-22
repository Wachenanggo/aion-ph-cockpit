"""Orchestrates the vendored GAC client for one browser session at a time.

Every method takes the caller's own ``AppSession``; nothing here is shared
between sessions except the HTTP connection pool and the library's
process-wide request budget.
"""
from __future__ import annotations

import logging
import re
import secrets
import time
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

from .._vendor.gac_connect import client as lib_client
from .._vendor.gac_connect.capabilities import Capabilities, equipment_from_capabilities, ranges_from_capabilities
from .._vendor.gac_connect.const import MIN_POLL_INTERVAL, REGIONS
from .._vendor.gac_connect.errors import CaptchaError, GacError, LoginError
from .._vendor.gac_connect.models import Vehicle
from .._vendor.gac_connect.phone import local_mobile
from .._vendor.gac_connect.puzzle import offset as puzzle_offset
from .._vendor.gac_connect.session import MemoryStore, Session
from ..config import Settings
from ..errors import AppError, map_gac_error
from ..security.sessions import AppSession, PendingLogin, TrackedCommand
from . import command_policy, feature_registry, probe, profiles
from .vehicle_view import capability_payload, reading_point, status_payload, vehicle_id, vehicle_summary

_LOGGER = logging.getLogger(__name__)

COMMAND_RESULT_TIMEOUT = 120.0
MAX_VERIFY_ATTEMPTS = 5
LOGIN_TTL = 10 * 60


def captcha_payload(c: Any) -> dict[str, Any]:
    return {"background": c.background, "piece": c.piece, "width": c.width, "height": c.height,
            "piece_width": c.piece_width, "max_x": c.width - c.piece_width}


class GacService:
    def __init__(self, settings: Settings, http_getter: Callable[[], aiohttp.ClientSession],
                 client_factory: Callable[..., Any] | None = None) -> None:
        self.settings = settings
        self._http = http_getter
        self._factory = client_factory or lib_client.GacClient

    # ---- helpers ---------------------------------------------------------
    def _new_client(self, region: str, session: Session | None = None) -> Any:
        store = MemoryStore(session or Session(region=region))
        return self._factory(region, self._http(), store, app_version=self.settings.gac_app_version)

    def normalize_phone(self, region: str, mobile: str) -> tuple[str, str]:
        if region not in self.settings.allowed_regions:
            raise AppError(400, "invalid_region", "That region is not available on this server.")
        if not isinstance(mobile, str) or len(mobile) > 32:
            raise AppError(400, "invalid_phone", "Enter a valid mobile number.")
        tel = REGIONS[region]["tel"]
        try:
            local = local_mobile(mobile, tel)
        except LoginError as err:
            raise map_gac_error(err, during="phone") from None
        if region == "PH" and not (len(local) == 10 and local.startswith("9")):
            raise AppError(400, "invalid_phone",
                           "Enter a Philippine mobile number such as 0917 123 4567 or +63 917 123 4567.")
        if not local.isdigit() or not 4 <= len(local) <= 14:
            raise AppError(400, "invalid_phone", "Enter a valid mobile number.")
        return local, f"{tel}{local}"

    def _require_signed_in(self, s: AppSession) -> None:
        if not s.signed_in:
            raise AppError(401, "not_signed_in", "Sign in first.")

    def _selected(self, s: AppSession) -> Vehicle:
        self._require_signed_in(s)
        if not s.selected or s.selected not in s.vehicles:
            raise AppError(409, "no_vehicle_selected", "Select a vehicle first.")
        return s.vehicles[s.selected]

    def _fail(self, s: AppSession, err: Exception, during: str) -> AppError:
        app_err = map_gac_error(err, during=during)
        s.record_error(app_err.message)
        if app_err.code in {"gac_session_expired"}:
            s.signed_in_at = None
        return app_err

    # ---- sign-in ---------------------------------------------------------
    async def start_login(self, s: AppSession, region: str, mobile: str) -> dict[str, Any]:
        local, e164 = self.normalize_phone(region, mobile)
        if self.settings.allowed_phones and e164 not in self.settings.allowed_phones:
            raise AppError(403, "phone_not_allowed", "This number is not allowed to sign in on this server.")
        client = self._new_client(region)
        try:
            captcha = await client.start_captcha()
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            raise self._fail(s, err, "captcha") from None
        # A new sign-in replaces any earlier one in this browser session.
        s.client, s.signed_in_at = client, None
        s.vehicles, s.selected, s.capabilities, s.last_status = {}, None, None, None
        s.pending = PendingLogin(region=region, mobile_local=local, e164=e164)
        s.record_ok()
        return {"step": "captcha", "captcha": captcha_payload(captcha),
                "phone_display": f"{e164[:3]} {'•' * (len(e164) - 7)}{e164[-4:]}"}

    def _pending(self, s: AppSession) -> PendingLogin:
        p = s.pending
        if p is None or s.client is None:
            raise AppError(409, "no_login_in_progress", "Start the sign-in again.")
        if time.time() - p.started > LOGIN_TTL:
            s.pending = None
            raise AppError(409, "login_expired", "This sign-in attempt expired. Start again.")
        return p

    async def new_puzzle(self, s: AppSession) -> dict[str, Any]:
        p = self._pending(s)
        if p.sms_sent:
            raise AppError(409, "sms_already_sent", "The code was already sent. Enter it, or start again.")
        try:
            captcha = await s.client.start_captcha()
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            raise self._fail(s, err, "captcha") from None
        p.puzzle_attempts += 1
        return {"step": "captcha", "captcha": captcha_payload(captcha)}

    async def submit_puzzle(self, s: AppSession, x: Any) -> dict[str, Any]:
        p = self._pending(s)
        if p.sms_sent:
            raise AppError(409, "sms_already_sent", "The code was already sent. Enter it, or start again.")
        try:
            x = puzzle_offset(x)
        except ValueError:
            raise AppError(400, "invalid_offset", "Invalid puzzle position.") from None
        try:
            await s.client.request_sms(p.mobile_local, x)
        except CaptchaError:
            # Wrong slide: the user gets a fresh puzzle; nothing else was sent.
            try:
                captcha = await s.client.start_captcha()
            except (GacError, aiohttp.ClientError, TimeoutError) as err:
                raise self._fail(s, err, "captcha") from None
            p.puzzle_attempts += 1
            return {"step": "captcha", "retry": True, "captcha": captcha_payload(captcha),
                    "message": "Not quite. Here is a new puzzle."}
        except LoginError as err:
            s.pending = None
            raise self._fail(s, err, "sms") from None
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            raise self._fail(s, err, "sms") from None
        p.sms_sent = True
        s.record_ok()
        return {"step": "code", "message": "A verification code was sent by SMS."}

    async def verify_code(self, s: AppSession, code: Any) -> dict[str, Any]:
        p = self._pending(s)
        if not p.sms_sent:
            raise AppError(409, "sms_not_sent", "Complete the puzzle first.")
        if not isinstance(code, str) or not code.isdigit() or not 4 <= len(code) <= 8:
            raise AppError(400, "invalid_code", "Enter the numeric code from the SMS.")
        if p.verify_attempts >= MAX_VERIFY_ATTEMPTS:
            s.pending = None
            raise AppError(429, "too_many_attempts", "Too many wrong codes. Start the sign-in again.")
        p.verify_attempts += 1
        try:
            await s.client.login_sms(p.mobile_local, code)
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            raise self._fail(s, err, "verify") from None
        s.pending = None
        s.signed_in_at = time.time()
        s.record_ok()
        _LOGGER.info("sign-in completed for region %s", p.region)
        vehicles = await self.load_vehicles(s)
        return {"step": "vehicles", "vehicles": vehicles}

    # ---- vehicles --------------------------------------------------------
    async def load_vehicles(self, s: AppSession) -> list[dict[str, Any]]:
        self._require_signed_in(s)
        try:
            found = await s.client.list_vehicles()
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            raise self._fail(s, err, "vehicle list") from None
        s.vehicles = {vehicle_id(self.settings.session_secret, v.vin): v for v in found}
        if s.selected not in s.vehicles:
            s.selected = None
        if len(s.vehicles) == 1:
            await self.select_vehicle(s, next(iter(s.vehicles)))
        s.record_ok()
        return self.vehicle_list(s)

    def vehicle_list(self, s: AppSession) -> list[dict[str, Any]]:
        return [dict(vehicle_summary(self.settings.session_secret, v), selected=vid == s.selected)
                for vid, v in s.vehicles.items()]

    async def select_vehicle(self, s: AppSession, vid: Any) -> dict[str, Any]:
        self._require_signed_in(s)
        if not isinstance(vid, str) or vid not in s.vehicles:
            # Same answer for "not yours" and "does not exist".
            raise AppError(404, "vehicle_not_found", "Vehicle not found.")
        v = s.vehicles[vid]
        s.selected = vid
        s.last_status, s.last_status_at, s.commands, s.history = None, None, {}, []
        s.capabilities = Capabilities(model=v.model)
        s.capability_ranges, s.capability_source = {}, "unavailable"
        s.capability_raw, s.alerts_cache, s.plans_cache = None, None, None
        await self._load_capabilities(s, v)
        return vehicle_summary(self.settings.session_secret, v)

    async def _load_capabilities(self, s: AppSession, v: Vehicle) -> None:
        try:
            data = await s.client.get_control_capabilities(v.vin)
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            # Not fatal: commands stay disabled until the list can be read.
            _LOGGER.info("capability list unavailable: %s", type(err).__name__)
            return
        s.capability_raw = data if isinstance(data, dict) else None
        # Whole numbers sent as "7" or 7.0 are made integers first; the parser accepts integers only.
        data = feature_registry.normalize_capabilities(data)
        flags = equipment_from_capabilities(data)
        if flags:
            s.capabilities.observe_equipment(flags, replace=True)
            s.capability_ranges = ranges_from_capabilities(data)
            s.capability_source = "vehicle_list"

    async def capabilities(self, s: AppSession) -> dict[str, Any]:
        v = self._selected(s)
        if s.capability_source == "unavailable":
            await self._load_capabilities(s, v)
        out = capability_payload(s.capabilities, s.capability_ranges, s.capability_source)
        out["actions"] = {
            name: dict(command_policy.availability(a, s.capabilities, s.capability_ranges),
                       label=a.label, confirm=a.confirm, warning=a.warning)
            for name, a in command_policy.ACTIONS.items()
        }
        return out

    # ---- status ----------------------------------------------------------
    async def status(self, s: AppSession, *, refresh: bool) -> dict[str, Any]:
        v = self._selected(s)
        now = time.time()
        min_gap = max(self.settings.status_min_interval, MIN_POLL_INTERVAL)
        fresh_enough = s.last_status_at is not None and now - s.last_status_at < min_gap
        if s.last_status is not None and (fresh_enough or not refresh):
            return status_payload(s.last_status, caps=s.capabilities, model=v.model,
                                  fetched_at=s.last_status_at, source="cached", history=s.history)
        try:
            st = await s.client.get_status(v.vin)
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            app_err = self._fail(s, err, "status read")
            if s.last_status is not None and app_err.status != 401:
                return status_payload(s.last_status, caps=s.capabilities, model=v.model,
                                      fetched_at=s.last_status_at, source="cached", stale_error=app_err.message,
                                      history=s.history)
            raise app_err from None
        s.last_status, s.last_status_at = st, time.time()
        s.add_reading(reading_point(st, s.last_status_at))
        if s.capabilities is not None:
            s.capabilities.observe(st)
        s.record_ok()
        s.last_error = None
        return status_payload(st, caps=s.capabilities, model=v.model, fetched_at=s.last_status_at, source="live",
                              history=s.history)

    # ---- read-only probe -------------------------------------------------
    async def raw_status(self, s: AppSession) -> dict[str, Any]:
        """The car's whole last status report, sanitized, plus an outline of its accessors."""
        v = self._selected(s)
        if s.last_status is None:
            await self.status(s, refresh=True)
        report = s.last_status.raw if s.last_status is not None else {}
        return {
            "read_at": int(s.last_status_at * 1000) if s.last_status_at else None,
            "outline": probe.report_outline(report),
            "report": probe.sanitize(report),
            "model": v.model,
            "note": "Sanitized: identifiers, credentials and position are redacted on the server.",
        }

    async def raw_capabilities(self, s: AppSession) -> dict[str, Any]:
        v = self._selected(s)
        if s.capability_raw is None:
            await self._load_capabilities(s, v)
        return {"available": s.capability_raw is not None, "capabilities": probe.sanitize(s.capability_raw or {})}

    async def alerts(self, s: AppSession, *, max_age: float = 300.0) -> dict[str, Any]:
        """The car's alert list (GAC's "Vehicle alarm" page). Read at most every five minutes.

        A failure is reported in the answer, never as a sign-out: the alert list uses GAC's
        account API, which can end independently of the vehicle session.
        """
        v = self._selected(s)
        now = time.time()
        if s.alerts_cache is not None and now - s.alerts_cache[0] < max_age:
            return {"available": True, "state": "ok", "read_at": int(s.alerts_cache[0] * 1000),
                    "items": s.alerts_cache[1]}
        try:
            page = await s.client.get_alarms(v.vin)
            items = probe.alerts_payload(page)
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.info("alert list unavailable: %s", type(err).__name__)
            app_err = map_gac_error(err, during="alert list")
            # Never keep showing an older list once GAC has refused: it is no longer current.
            s.alerts_cache = None
            expired = app_err.code in {"gac_account_session_ended", "gac_session_expired"}
            return {"available": False, "state": "session_expired" if expired else "unavailable",
                    "read_at": None, "items": [], "reason": app_err.message}
        s.alerts_cache = (now, items)
        return {"available": True, "state": "ok", "read_at": int(now * 1000), "items": items}

    async def departure_plans(self, s: AppSession, *, max_age: float = 300.0) -> dict[str, Any]:
        """The departure plans saved in the GAC app, read only when asked. Read-only: nothing is changed."""
        v = self._selected(s)
        now = time.time()
        if s.plans_cache is not None and now - s.plans_cache[0] < max_age:
            return {"available": True, "read_at": int(s.plans_cache[0] * 1000), "items": s.plans_cache[1]}
        try:
            items = probe.departure_plans_payload(await s.client.get_departure_plans(v.vin))
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            # Reported in the answer only: a refusal here says nothing about the vehicle session.
            s.plans_cache = None
            return {"available": False, "read_at": None, "items": [],
                    "reason": map_gac_error(err, during="departure plans").message}
        if items is None:
            return {"available": False, "read_at": None, "items": [],
                    "reason": "GAC answered in a form this cockpit does not recognise."}
        s.plans_cache = (now, items)
        return {"available": True, "read_at": int(now * 1000), "items": items}

    # ---- vehicle profile and feature registry ------------------------------
    async def features(self, s: AppSession, profile_id: Any) -> dict[str, Any]:
        """Detection, the chosen profile and the capability registry for the selected vehicle.

        ``profile_id`` is the user's manual choice (or None). The choice only changes the
        equipment shown; remote control always follows the car's capability list.
        """
        v = self._selected(s)
        if s.capability_source == "unavailable":
            await self._load_capabilities(s, v)
        detection = profiles.detect(v.model)
        manual = profiles.get_profile(profile_id)
        if profile_id not in (None, "") and manual is None:
            raise AppError(422, "unknown_profile", "Unknown vehicle profile.")
        chosen = manual or profiles.get_profile(detection["profile"])
        actions = {name: command_policy.availability(a, s.capabilities, s.capability_ranges)
                   for name, a in command_policy.ACTIONS.items()}
        registry = feature_registry.build(s.capability_raw, actions, chosen)
        return {
            "detection": detection,
            "profile": chosen,
            "selection": "manual" if manual else ("detected" if chosen else "none"),
            "profiles": profiles.profile_summaries(),
            **registry,
        }

    # ---- commands --------------------------------------------------------
    async def run_command(self, s: AppSession, name: Any, params: Any, confirmed: Any) -> dict[str, Any]:
        v = self._selected(s)
        action = command_policy.ACTIONS.get(name) if isinstance(name, str) else None
        if action is None:
            raise AppError(400, "unknown_action", "Unknown action.")
        avail = command_policy.availability(action, s.capabilities, s.capability_ranges)
        if avail["state"] != "available":
            raise AppError(409, "action_unavailable", avail["reason"])
        if action.confirm and confirmed is not True:
            raise AppError(428, "confirmation_required", "Confirm this action first.",
                           extra={"warning": action.warning})
        try:
            kwargs = command_policy.validate_params(action, params, s.capability_ranges)
            if action.name == "charge_schedule":
                command_policy.check_window(kwargs, ZoneInfo(s.client.timezone))
        except ValueError as err:
            raise AppError(422, "invalid_parameters", str(err)[:200]) from None
        if s.command_lock.locked():
            raise AppError(409, "command_in_progress", "Another command is still being sent.")
        async with s.command_lock:
            try:
                resp = await command_policy.dispatch(s.client, action, v.vin, kwargs)
            except (GacError, aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise self._fail(s, err, f"command {action.name}") from None
        gac_sid = lib_client.command_session_id(resp)
        cid = secrets.token_urlsafe(12)
        s.commands[cid] = TrackedCommand(name=action.name, vin=v.vin, gac_session_id=gac_sid)
        if len(s.commands) > 20:
            for old in sorted(s.commands, key=lambda k: s.commands[k].started)[:-20]:
                s.commands.pop(old, None)
        s.last_status_at = None   # allow an immediate fresh read after a command
        s.record_ok()
        _LOGGER.info("command %s accepted by GAC", action.name)
        return {"command_id": cid, "action": action.name, "state": "accepted", "can_poll": gac_sid is not None,
                "message": "GAC accepted the command. Waiting for the vehicle to confirm."}

    async def command_result(self, s: AppSession, cid: Any) -> dict[str, Any]:
        self._selected(s)
        tracked = s.commands.get(cid) if isinstance(cid, str) else None
        if tracked is None:
            raise AppError(404, "command_not_found", "Command not found.")
        out = {"command_id": cid, "action": tracked.name, "state": tracked.state, "detail": tracked.detail,
               "code": tracked.code}
        if tracked.state in {"succeeded", "failed", "unknown"}:
            return out
        if tracked.gac_session_id is None:
            tracked.state, tracked.detail = "unknown", "GAC gave no result id. Refresh the status to check."
            _LOGGER.info("command %s result: unknown (no result id)", tracked.name)
            return dict(out, state=tracked.state, detail=tracked.detail)
        if time.time() - tracked.started > COMMAND_RESULT_TIMEOUT:
            tracked.state, tracked.detail = "unknown", "No result from the vehicle yet. Refresh the status to check."
            _LOGGER.info("command %s result: unknown (no answer in time, last code %s)", tracked.name, tracked.code)
            return dict(out, state=tracked.state, detail=tracked.detail)
        try:
            result = await s.client.poll_command_result(tracked.vin, tracked.gac_session_id)
        except (GacError, aiohttp.ClientError, TimeoutError) as err:
            app_err = self._fail(s, err, "command result")
            return dict(out, state=tracked.state, detail=app_err.message, retry_after=app_err.retry_after)
        if result is not None and re.fullmatch(r"[A-Za-z0-9._-]{1,24}", str(result.code or "")):
            tracked.code = str(result.code)
        if result is None:
            tracked.state = "executing"
        elif result.ok is True:
            tracked.state, tracked.detail = "succeeded", "The vehicle confirmed the command."
            action = command_policy.ACTIONS[tracked.name]
            if s.capabilities is not None:
                s.capabilities.confirm_command(action.command)
            s.last_status_at = None
        elif result.ok is False:
            why = result.reason or "the vehicle refused the command"
            if result.details:
                why += " (" + "; ".join(result.details) + ")"
            tracked.state, tracked.detail = "failed", f"Failed: {why}."
        else:
            tracked.state = "executing"
        if tracked.state in {"succeeded", "failed"}:
            _LOGGER.info("command %s result: %s (code %s, %.0f s) %s", tracked.name, tracked.state, tracked.code,
                         time.time() - tracked.started, tracked.detail if tracked.state == "failed" else "")
        return dict(out, state=tracked.state, detail=tracked.detail, code=tracked.code)

    # ---- diagnostics -----------------------------------------------------
    def diagnostics(self, s: AppSession) -> dict[str, Any]:
        gs = s.client.session if s.client is not None else None
        return {
            "signed_in": s.signed_in,
            "region": s.pending.region if s.pending else (gs.region if gs else None),
            "gac_session": {
                "access_token_valid": bool(gs and gs.access_valid),
                "refresh_token_valid": bool(gs and gs.refresh_valid),
                "expired": bool(gs and gs.expired),
                "access_expires_at": gs.expire_time if gs else None,
            },
            "restored_from_vault": s.restored_from_vault,
            "last_ok_at": int(s.last_ok_at * 1000) if s.last_ok_at else None,
            "last_error": s.last_error,
            "last_error_at": int(s.last_error_at * 1000) if s.last_error_at else None,
            "last_status_at": int(s.last_status_at * 1000) if s.last_status_at else None,
            "capability_source": s.capability_source,
            "vehicle_selected": s.selected is not None,
        }

    # ---- vault restore ---------------------------------------------------
    async def restore(self, s: AppSession, data: dict) -> bool:
        region = data.get("region")
        if region not in self.settings.allowed_regions:
            return False
        gac_session = Session.from_dict(data["session"])
        if not gac_session.token or gac_session.expired:
            return False
        s.client = self._new_client(region, gac_session)
        await s.client.load()
        s.signed_in_at = float(data["signed_in_at"])
        s.restored_from_vault = True
        vehicles = data.get("vehicles") or []
        for rec in vehicles if isinstance(vehicles, list) else []:
            if isinstance(rec, dict) and isinstance(rec.get("vin"), str):
                v = Vehicle(vin=rec["vin"], plate=rec.get("plate"), model=rec.get("model"),
                            color=rec.get("color"), default=bool(rec.get("default")))
                s.vehicles[vehicle_id(self.settings.session_secret, v.vin)] = v
        vin = data.get("vin")
        if isinstance(vin, str):
            vid = vehicle_id(self.settings.session_secret, vin)
            if vid in s.vehicles:
                s.selected = vid
                s.capabilities = Capabilities(model=s.vehicles[vid].model)
        return True
