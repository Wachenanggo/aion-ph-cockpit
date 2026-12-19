"""End-to-end protocol tests of the real vendored client in the PH region.

The client encrypts and signs exactly as it would against GAC; FakeGacServer
decrypts each request with the library's key material, so these tests check
what would really go over the wire for a Philippine account.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json

import pytest

from app._vendor.gac_connect.errors import CaptchaError, LoginError, RateLimitedError
from app._vendor.gac_connect.signing import IOV_FIELDS, MAIN_FIELDS, sign
from tests.conftest import TEST_VIN, FakeGacServer, make_real_client


def run(coro):
    return asyncio.run(coro)


def _sign_in(server, limiter, x=120, code="246810"):
    client = make_real_client(server, limiter)

    async def flow():
        captcha = await client.start_captcha()
        await client.request_sms("0917 123 4567", x)
        await client.login_sms("0917 123 4567", code)
        return client, captcha
    return run(flow())


def test_captcha_request_targets_ph_backend(gac_server, fast_limiter):
    client = make_real_client(gac_server, fast_limiter)
    captcha = run(client.start_captcha())
    req = gac_server.requests[0]
    assert req["host"] == FakeGacServer.MAIN_HOST
    assert req["path"] == "/gateway/v1/support/api/captcha/v1/get/sec"
    assert req["body"] == {"captchaType": "blockPuzzle"}
    assert req["headers"]["region"] == "PH"
    assert req["headers"]["fnc-client-timezone"] == "Asia/Manila"
    assert captcha.width == 310 and captcha.piece_width == 47


def test_sms_payload_uses_plus63_and_local_number(gac_server, fast_limiter):
    _sign_in(gac_server, fast_limiter)
    sms = next(r for r in gac_server.requests if r["path"].endswith("/send-verify-code/sec"))
    assert sms["body"]["countryTelCode"] == "+63"
    assert sms["body"]["mobile"] == "9171234567"
    assert sms["body"]["msgBizCode"] == "userLogin"
    assert sms["body"]["captchaType"] == "blockPuzzle"
    assert sms["body"]["captchaTicket"] and sms["body"]["captchaRandomStr"]
    login = next(r for r in gac_server.requests if r["path"].endswith("/login/code/sec"))
    assert login["body"]["countryTelCode"] == "+63"
    assert login["body"]["mobile"] == "9171234567"
    assert login["body"]["verifyCodeTicket"] == "sms-ticket"


def test_full_sign_in_establishes_iov_session(gac_server, fast_limiter):
    client, _ = _sign_in(gac_server, fast_limiter)
    assert client.session.token == "iov-token"
    assert client.session.access_valid and client.session.refresh_valid
    sso = next(r for r in gac_server.requests if r["path"] == "/gateway/sso/login")
    assert sso["host"] == FakeGacServer.IOV_HOST
    assert sso["body"] == {"ticket": "sso-ticket"}


def test_requests_are_signed_with_profile_keys(gac_server, fast_limiter):
    _sign_in(gac_server, fast_limiter)
    m = gac_server.m
    for req in gac_server.requests:
        main = req["host"] == FakeGacServer.MAIN_HOST
        fields, key = (MAIN_FIELDS, m.main_hmac) if main else (IOV_FIELDS, m.iov_hmac)
        assert req["headers"]["sig"] == sign(req["headers"], req["wrapper"], fields=fields, hmac_key=key)


def test_signing_matches_reference_hmac():
    headers = {"fnc-app-id": "app-android", "fnc-requestId": "00000001", "fnc-timestamp": "1700000000000"}
    body = {"encryptKey": "k", "encryptData": "d"}
    key = b"secret"
    canonical = ("body" + json.dumps(body, separators=(",", ":")) + "fnc-app-id" + "app-android"
                 + "fnc-requestId" + "00000001" + "fnc-timestamp" + "1700000000000")
    expected = hmac.new(key, canonical.encode(), hashlib.sha256).hexdigest().upper()
    assert sign(headers, body, fields=MAIN_FIELDS, hmac_key=key) == expected
    assert "fnc-version" in IOV_FIELDS


def test_wrong_puzzle_raises_captcha_error(gac_server, fast_limiter):
    with pytest.raises(CaptchaError):
        _sign_in(gac_server, fast_limiter, x=10)
    assert not any(r["path"].endswith("/send-verify-code/sec") for r in gac_server.requests)


def test_wrong_code_raises_login_error(gac_server, fast_limiter):
    with pytest.raises(LoginError):
        _sign_in(gac_server, fast_limiter, code="000000")


def test_vehicle_discovery_and_status(gac_server, fast_limiter):
    client, _ = _sign_in(gac_server, fast_limiter)

    async def reads():
        vehicles = await client.list_vehicles()
        status = await client.get_status(vehicles[0].vin)
        caps = await client.get_control_capabilities(vehicles[0].vin)
        return vehicles, status, caps
    vehicles, status, caps = run(reads())
    assert [v.vin for v in vehicles] == [TEST_VIN]
    assert vehicles[0].model == "AION UT"
    assert status.soc == 72.0 and status.range_km == 296
    assert status.charging is True and status.plugged_in is True
    assert status.charge_power_kw == pytest.approx(6.08)
    assert status.locked is True
    assert status.latitude == pytest.approx(14.5547)
    st = next(r for r in gac_server.requests if r["path"].endswith("/get_vehicle_status"))
    assert st["host"] == FakeGacServer.IOV_HOST
    assert st["headers"]["token"] == "iov-token"
    assert st["headers"]["fnc-icv-timezone"] == "Asia/Manila"
    assert st["headers"]["fnc-sensitive-fields"] == "vin"
    assert st["headers"]["vin"] != TEST_VIN          # the VIN header is encrypted
    assert "capabilities" in caps


def test_lock_command_body(gac_server, fast_limiter):
    client, _ = _sign_in(gac_server, fast_limiter)
    resp = run(client.lock(TEST_VIN))
    cmd = gac_server.requests[-1]
    assert cmd["path"].endswith("/access_gateway/door/lock")
    assert cmd["body"] == {"vin": TEST_VIN}
    assert resp["code"] == 13001


def test_climate_command_body_validated(gac_server, fast_limiter):
    client, _ = _sign_in(gac_server, fast_limiter)
    run(client.climate_on(TEST_VIN, temperature=22.3, minutes=15))
    cmd = gac_server.requests[-1]
    assert cmd["path"].endswith("/air_condition/open")
    assert cmd["body"]["identifier"] == {"vin": TEST_VIN, "grade": 2, "duration": 15}
    assert cmd["body"]["operations"][0]["temperature"] == 22.5
    with pytest.raises(ValueError):
        run(client.climate_on(TEST_VIN, temperature=40, minutes=15))


def test_http_429_maps_to_rate_limited(gac_server, fast_limiter):
    client = make_real_client(gac_server, fast_limiter)
    gac_server.next_status = 429
    with pytest.raises(RateLimitedError) as exc:
        run(client.start_captcha())
    assert exc.value.retry_after >= 60
    # The limiter now refuses locally without sending anything.
    before = len(gac_server.requests)
    with pytest.raises(RateLimitedError):
        run(client.start_captcha())
    assert len(gac_server.requests) == before


def test_command_budget_enforced_locally(gac_server):
    from app._vendor.gac_connect.limits import Limiter

    client, _ = _sign_in(gac_server, Limiter(min_gap=0, command_budgets=((60, 2),)))
    client._limiters = (Limiter(min_gap=0, command_budgets=((60, 2),)),)
    run(client.lock(TEST_VIN))
    run(client.lock(TEST_VIN))
    sent = len(gac_server.requests)
    with pytest.raises(RateLimitedError):
        run(client.lock(TEST_VIN))
    assert len(gac_server.requests) == sent
