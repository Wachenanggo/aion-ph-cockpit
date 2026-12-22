"""Shared fixtures.

Two kinds of doubles, neither of which touches the network or real accounts:

* ``FakeGacServer`` stands in for GAC's two HTTPS backends at the protocol level.
  It decrypts what the real vendored ``GacClient`` sends with the library's own
  key material and answers with properly encrypted envelopes, so the real
  encryption, signing, header and payload code paths run end to end.
* ``FakeClient`` replaces ``GacClient`` for API/security tests of this app.
"""
from __future__ import annotations

import copy
import json
import os
import time
from typing import Any

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("GAC_CONNECT_LIMITS", "/tmp/gac-connect-tests/limits.json")

import pytest
from fastapi.testclient import TestClient

from app._vendor.gac_connect.crypto import decrypt_envelope, encrypt_envelope
from app._vendor.gac_connect.errors import CaptchaError, LoginError
from app._vendor.gac_connect.keys import load_material
from app._vendor.gac_connect.limits import Limiter
from app._vendor.gac_connect.models import Vehicle, VehicleStatus
from app._vendor.gac_connect.push import PushResult
from app._vendor.gac_connect.session import Session
from app.config import Settings

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
TEST_VIN = "LMGTEST0000000001"   # synthetic, not a real vehicle

SAMPLE_REPORT = {
    "drivingOverviewAccessors": [{"remainElectricityPercentage": 0.72, "remainVoyageCourse": 296,
                                  "totalVoyageCourse": 8421}],
    "chargingAccessors": [{"chargingStatus": 2, "chargingVoltage": 380, "chargingCurrent": 16,
                           "estimatedChargedDuration": 95}],
    "chargerAccessors": [{"plug": 1, "lock": 0}],
    "environmentAccessors": [{"temperatureInsideCar": 31, "temperatureOutsideCar": 33}],
    "batteryAccessors": [{"voltage": 12.6}],
    "doorAccessors": [{"door": i, "lock": 0, "openMode": 0} for i in range(1, 5)],
    "windowAccessors": [{"window": i, "openMode": 0} for i in range(1, 5)],
    "airConditionAccessors": [{"airConditionStatus": 0, "temperature": 24}],
    "positionAccessors": [{"latitude": 14.5547, "longitude": 121.0244}],
}


def load_fixture(name: str) -> Any:
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return json.load(fh)


def make_settings(**overrides: Any) -> Settings:
    base = dict(app_env="test", session_secret="t" * 40, encryption_key=None, region="PH",
                allowed_regions=("PH",), cookie_secure=True)
    base.update(overrides)
    return Settings(**base)


# ---------------------------------------------------------------- protocol double
class _Resp:
    def __init__(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.status, self._body, self.headers = status, body, headers or {}

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeGacServer:
    """Plays GAC's main API and IoV gateway. Records every decrypted request."""

    MAIN_HOST = "sg-app-api.gac-international.com"
    IOV_HOST = "sea-public-iov-sdk-access.gac-international.com"

    def __init__(self) -> None:
        self.m = load_material()
        self.requests: list[dict] = []
        self.correct_x = 120
        self.sms_code = "246810"
        self.vehicles = [{"vin": TEST_VIN, "plateNo": "NBC 1234", "vehStyleName": "AION UT", "defaultFlag": 1}]
        self.status_report = copy.deepcopy(SAMPLE_REPORT)
        self.capabilities = load_fixture("ut_capabilities.json")
        self.next_status: int | None = None   # force an HTTP status for the next request

    def _reply(self, host: str, body: Any) -> _Resp:
        pub = self.m.main.public if host == self.MAIN_HOST else self.m.iov_response.public
        wrapper, _, _ = encrypt_envelope(body, pub)
        return _Resp(200, json.dumps(wrapper).encode())

    def post(self, url: str, *, data: bytes, headers: dict, **_: Any) -> _Resp:
        host, path = url.removeprefix("https://").split("/", 1)
        path = "/" + path
        priv = self.m.main.private if host == self.MAIN_HOST else self.m.iov_response.private
        body = decrypt_envelope(json.loads(data), priv)
        self.requests.append({"host": host, "path": path, "headers": dict(headers), "body": body,
                              "wrapper": json.loads(data)})
        if self.next_status is not None:
            status, self.next_status = self.next_status, None
            return _Resp(status, b"{}", {"Retry-After": "120"})
        return self._reply(host, self.route(host, path, body, headers))

    def route(self, host: str, path: str, body: Any, headers: dict) -> Any:
        ok = {"success": True, "code": "0000"}
        if path.endswith("/captcha/v1/get/sec"):
            return dict(ok, data={"originalImageBase64": "QkFDSw==", "jigsawImageBase64": "UElFQ0U=",
                                  "secretKey": "k" * 32 + "@DS@" + "i" * 16, "token": "puzzle-token"})
        if path.endswith("/captcha/v1/check/sec"):
            from app._vendor.gac_connect.auth import Captcha

            c = Captcha("", "", "k" * 32 + "@DS@" + "i" * 16, "puzzle-token")
            return ok if body["pointJson"] == c.point_json(self.correct_x) else {"success": False, "code": 6111}
        if path.endswith("/send-verify-code/sec"):
            return dict(ok, data={"verifyCodeTicket": "sms-ticket"})
        if path.endswith("/login/code/sec"):
            if body["verifyCode"] != self.sms_code:
                return {"success": False, "code": "1004", "msg": "verification code error"}
            return dict(ok, data={"token": "main-token", "refreshToken": "main-refresh"})
        if path.endswith("/iam/sso/login/sec"):
            return dict(ok, data={"value": "sso-ticket"})
        if path.endswith("/sso/login"):
            now = int(time.time() * 1000)
            return dict(ok, data={"token": "iov-token", "refreshToken": "iov-refresh",
                                  "expireTime": now + 3_600_000, "rexpireTime": now + 30 * 86_400_000})
        if path.endswith("/refresh/token") and host == self.IOV_HOST:
            now = int(time.time() * 1000)
            return dict(ok, data={"token": "iov-token-2", "refreshToken": "iov-refresh-2",
                                  "expireTime": now + 3_600_000, "rexpireTime": now + 30 * 86_400_000})
        if "refresh" in path and host == self.MAIN_HOST:
            return dict(ok, data={"token": "main-token-2", "refreshToken": "main-refresh-2"})
        if path.endswith("/my-vehicle/list/sec"):
            return dict(ok, data={"bindVehicles": self.vehicles, "authorizedVehicles": []})
        if path.endswith("/get_vehicle_status"):
            return dict(ok, data={"results": [self.status_report], "online": True, "updateTime": 1_797_000_000_000})
        if path.endswith("/get_capability"):
            return {"code": "0", "data": self.capabilities}
        if path.endswith("/poll_access_response"):
            return {"code": "0000", "success": True, "data": {"identifier": {"sessionId": "cmd-session-1"}}}
        if "/access_gateway/" in path:
            return {"code": 13001, "data": {"sessionId": "cmd-session-1"}}
        return {"success": False, "code": "404"}


@pytest.fixture
def gac_server() -> FakeGacServer:
    return FakeGacServer()


@pytest.fixture
def fast_limiter():
    """A limiter without the 1 s spacing, so protocol tests run quickly."""
    return Limiter(min_gap=0)


def make_real_client(server: FakeGacServer, limiter: Limiter, region: str = "PH"):
    from app._vendor.gac_connect.client import GacClient

    client = GacClient(region, server)  # the fake server quacks like aiohttp.ClientSession.post
    client._limiters = (limiter,)       # test-only: skip the shared 1 s request spacing
    return client


# ---------------------------------------------------------------- app-level double
class FakeClient:
    """Replaces GacClient in API tests. Behaviour mirrors the library's contract."""

    instances: list[FakeClient] = []

    timezone = "Asia/Manila"
    plans: Any = []

    def __init__(self, region: str, http: Any, store: Any = None, *, app_version: str | None = None) -> None:
        self.region = region
        self.store = store
        self._session = Session(region=region)
        self.calls: list[tuple] = []
        self.correct_x = 120
        self.code = "246810"
        self.vehicles = [Vehicle(vin=TEST_VIN, plate="NBC 1234", model="AION UT", default=True)]
        self.capabilities = load_fixture("ut_capabilities.json")
        self.report = copy.deepcopy(SAMPLE_REPORT)
        self.status_error: Exception | None = None
        self.alarms: Any = {"list": []}
        self.alarms_error: Exception | None = None
        self.poll_result: Any = PushResult(True, "0000", None, {})
        FakeClient.instances.append(self)

    @property
    def session(self) -> Session:
        return self._session

    async def load(self) -> None:
        self._session = await self.store.load()

    async def start_captcha(self):
        from app._vendor.gac_connect.auth import Captcha

        self.calls.append(("start_captcha",))
        return Captcha("QkFDSw==", "UElFQ0U=", "k" * 32 + "@DS@" + "i" * 16, "tok")

    async def request_sms(self, mobile: str, x: int) -> None:
        self.calls.append(("request_sms", mobile, x))
        if x != self.correct_x:
            raise CaptchaError("puzzle position rejected")

    async def login_sms(self, mobile: str, code: str) -> None:
        self.calls.append(("login_sms", mobile))
        if code != self.code:
            raise LoginError("code login failed: verification code error")
        now = int(time.time() * 1000)
        self._session = Session(token="iov-token", refresh_token="iov-refresh", expire_time=now + 3_600_000,
                                rexpire_time=now + 86_400_000, main_token="m", main_refresh_token="mr",
                                region=self.region)

    async def list_vehicles(self):
        self.calls.append(("list_vehicles",))
        return list(self.vehicles)

    async def get_control_capabilities(self, vin: str) -> dict:
        self.calls.append(("get_control_capabilities", vin))
        return self.capabilities

    async def get_alarms(self, vin: str, *, page: int = 1, page_size: int = 20) -> dict:
        self.calls.append(("get_alarms", vin))
        if self.alarms_error:
            raise self.alarms_error
        return self.alarms

    async def get_status(self, vin: str) -> VehicleStatus:
        self.calls.append(("get_status", vin))
        if self.status_error:
            raise self.status_error
        return VehicleStatus.from_results(self.report, online=True, updated_ms=int(time.time() * 1000))

    async def _cmd(self, name: str, vin: str, **kw: Any) -> dict:
        self.calls.append((name, vin, kw))
        return {"code": 13001, "data": {"sessionId": "S-" + name}}

    async def climate_on(self, vin, **kw):
        return await self._cmd("climate_on", vin, **kw)

    async def climate_off(self, vin):
        return await self._cmd("climate_off", vin)

    async def climate_set_temperature(self, vin, temperature):
        return await self._cmd("climate_set_temperature", vin, temperature=temperature)

    async def climate_manual_on(self, vin, **kw):
        return await self._cmd("climate_manual_on", vin, **kw)

    async def lock(self, vin):
        return await self._cmd("lock", vin)

    async def unlock(self, vin):
        return await self._cmd("unlock", vin)

    async def command(self, vin, name, **kw):
        return await self._cmd(name, vin, **kw)

    async def set_seat_ventilation_level(self, vin, seat, level):
        return await self._cmd("set_seat_ventilation_level", vin, seat=seat, level=level)

    async def charge_now(self, vin, **kw):
        return await self._cmd("charge_now", vin, **kw)

    async def set_charge_window(self, vin, start, stop, **kw):
        return await self._cmd("set_charge_window", vin, start=start, stop=stop, **kw)

    async def get_departure_plans(self, vin):
        self.calls.append(("get_departure_plans", vin))
        if isinstance(self.plans, Exception):
            raise self.plans
        return self.plans

    async def resume_schedule(self, vin, **kw):
        return await self._cmd("resume_schedule", vin, **kw)

    async def poll_command_result(self, vin, sid):
        self.calls.append(("poll", vin, sid))
        return self.poll_result


@pytest.fixture
def app_factory():
    from app.main import create_app

    FakeClient.instances.clear()

    def make(**overrides: Any):
        return create_app(make_settings(**overrides), client_factory=FakeClient)
    return make


class Browser:
    """A TestClient plus the CSRF token, like the real page."""

    def __init__(self, app) -> None:
        self.c = TestClient(app, base_url="https://testserver")
        self.c.__enter__()
        self.csrf = self.c.get("/api/session").json()["csrf"]

    def get(self, path: str, **kw):
        return self.c.get(path, **kw)

    def post(self, path: str, json: Any = None, csrf: bool = True, **kw):
        headers = kw.pop("headers", {})
        if csrf:
            headers["x-csrf-token"] = self.csrf
        return self.c.post(path, json=json if json is not None else {}, headers=headers, **kw)

    def sign_in(self, mobile: str = "0917 123 4567") -> dict:
        r = self.post("/api/auth/start", {"region": "PH", "mobile": mobile, "acknowledge_session_conflict": True})
        assert r.status_code == 200, r.text
        r = self.post("/api/auth/puzzle", {"x": 120})
        assert r.json()["step"] == "code", r.text
        r = self.post("/api/auth/verify", {"code": "246810"})
        assert r.status_code == 200, r.text
        return r.json()

    def close(self) -> None:
        self.c.__exit__(None, None, None)


@pytest.fixture
def browser(app_factory):
    b = Browser(app_factory())
    yield b
    b.close()
