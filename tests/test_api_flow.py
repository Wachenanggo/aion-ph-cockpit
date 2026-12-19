"""The app's sign-in, vehicle, status and command flows against FakeClient."""
from __future__ import annotations

import pytest

from app._vendor.gac_connect.errors import AuthExpiredError, RateLimitedError, ResponseError
from app._vendor.gac_connect.push import PushResult
from tests.conftest import TEST_VIN, Browser, FakeClient


def client_of(browser: Browser) -> FakeClient:
    return FakeClient.instances[-1]


def test_session_bootstrap(browser):
    s = browser.get("/api/session").json()
    assert s["step"] == "start" and s["authenticated"] is False
    assert s["default_region"] == "PH"
    assert s["regions"] == [{"code": "PH", "name": "Philippines", "calling_code": "+63", "confirmed_upstream": False}]
    assert len(s["csrf"]) >= 32


def test_full_login_selects_single_vehicle(browser):
    out = browser.sign_in()
    assert out["step"] == "vehicles"
    (v,) = out["vehicles"]
    assert v["selected"] is True and v["model"] == "AION UT"
    assert TEST_VIN not in str(out)                  # full VIN never leaves the server
    assert v["vin_masked"].startswith("LMG") and v["vin_masked"].endswith("0001")
    c = client_of(browser)
    assert ("request_sms", "9171234567", 120) in c.calls
    assert ("login_sms", "9171234567") in c.calls
    assert c.region == "PH"
    s = browser.get("/api/session").json()
    assert s["authenticated"] and s["vehicle_selected"]


def test_acknowledgement_required(browser):
    r = browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567",
                                         "acknowledge_session_conflict": False})
    assert r.status_code == 400 and r.json()["error"]["code"] == "acknowledgement_required"
    assert not FakeClient.instances


def test_wrong_puzzle_returns_new_puzzle_without_sms(browser):
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    r = browser.post("/api/auth/puzzle", {"x": 5})
    body = r.json()
    assert r.status_code == 200 and body["step"] == "captcha" and body["retry"] is True
    assert body["captcha"]["max_x"] == 263
    assert browser.get("/api/session").json()["step"] == "captcha"


@pytest.mark.parametrize("x", [-1, 264, 10_000])
def test_puzzle_offset_validated(browser, x):
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    r = browser.post("/api/auth/puzzle", {"x": x})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_offset"


def test_code_before_sms_refused(browser):
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    r = browser.post("/api/auth/verify", {"code": "123456"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "sms_not_sent"


def test_wrong_code_then_lockout(browser):
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    browser.post("/api/auth/puzzle", {"x": 120})
    for _ in range(5):
        r = browser.post("/api/auth/verify", {"code": "000000"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "code_rejected"
        assert "000000" not in r.text
    r = browser.post("/api/auth/verify", {"code": "246810"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_attempts"
    assert browser.get("/api/session").json()["step"] == "start"


@pytest.mark.parametrize("code", ["12ab56", "12", "123456789", "  "])
def test_code_format_validated(browser, code):
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    browser.post("/api/auth/puzzle", {"x": 120})
    r = browser.post("/api/auth/verify", {"code": code})
    assert r.status_code in (400, 422)


def test_status_payload_live_then_cached(browser):
    browser.sign_in()
    r = browser.get("/api/vehicle/status?refresh=true")
    st = r.json()
    assert r.status_code == 200 and st["source"] == "live"
    assert st["battery"]["soc_percent"] == 72.0 and st["battery"]["range_km"] == 296
    assert st["charging"]["state"] == "charging" and st["charging"]["power_kw"] == pytest.approx(6.08)
    assert st["body"]["locked"] is True and st["body"]["doors_open"] is False
    assert st["location"]["available"] is True
    assert r.headers["cache-control"] == "no-store"
    # A second forced read within 30 s is served from cache without calling GAC.
    calls = len([c for c in client_of(browser).calls if c[0] == "get_status"])
    st2 = browser.get("/api/vehicle/status?refresh=true").json()
    assert st2["source"] == "cached"
    assert len([c for c in client_of(browser).calls if c[0] == "get_status"]) == calls


def test_missing_values_are_null_not_invented(browser):
    browser.sign_in()
    client_of(browser).report = {"drivingOverviewAccessors": [{"remainElectricityPercentage": 0.5}]}
    st = browser.get("/api/vehicle/status?refresh=true").json()
    assert st["battery"]["soc_percent"] == 50.0
    assert st["battery"]["range_km"] is None
    assert st["charging"]["state"] is None
    assert st["body"]["locked"] is None
    assert st["location"] == {"latitude": None, "longitude": None, "available": False}
    # Aion UT has no tyre-pressure telemetry: reported as unsupported, not zero.
    assert st["tyres"]["items"] == [] and st["tyres"]["supported"] == "unsupported"


def test_status_error_falls_back_to_cache_with_flag(browser):
    browser.sign_in()
    browser.get("/api/vehicle/status?refresh=true")
    app = browser.c.app
    s = next(iter(app.state.sessions._sessions.values()))
    s.last_status_at -= 60
    client_of(browser).status_error = ResponseError("Could not reach GAC")
    st = browser.get("/api/vehicle/status?refresh=true").json()
    assert st["source"] == "cached" and "GAC did not give a usable answer" in st["stale_error"]
    diag = browser.get("/api/diagnostics").json()
    assert diag["last_error"]


def test_expired_gac_session_requires_sign_in(browser):
    browser.sign_in()
    client_of(browser).status_error = AuthExpiredError("session expired; sign in again")
    r = browser.get("/api/vehicle/status?refresh=true")
    assert r.status_code == 401 and r.json()["error"]["code"] == "gac_session_expired"
    assert browser.get("/api/session").json()["authenticated"] is False


def test_gac_rate_limit_is_surfaced(browser):
    browser.sign_in()
    client_of(browser).status_error = RateLimitedError("slow down", retry_after=90)
    r = browser.get("/api/vehicle/status?refresh=true")
    assert r.status_code == 429 and r.headers["retry-after"] == "90"
    assert r.json()["error"]["code"] == "gac_rate_limited"


def test_capabilities_drive_actions(browser):
    browser.sign_in()
    caps = browser.get("/api/vehicle/capabilities").json()
    assert caps["source"] == "vehicle_list"
    acts = caps["actions"]
    assert acts["climate_on"]["state"] == "available" and acts["climate_on"]["confirm"] is True
    assert acts["lock"]["state"] == "available" and acts["lock"]["confirm"] is False
    assert acts["unlock"]["confirm"] is True
    assert caps["ranges"]["fan_speeds"] == [1, 2, 3, 4, 5, 6, 7]
    assert caps["features"]["sunroof"]["state"] == "unsupported"


def test_no_capability_list_means_no_commands(browser):
    FakeClient.capabilities_override = True
    browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True})
    client_of(browser).capabilities = {}   # an empty/partial answer proves nothing
    browser.post("/api/auth/puzzle", {"x": 120})
    browser.post("/api/auth/verify", {"code": "246810"})
    acts = browser.get("/api/vehicle/capabilities").json()["actions"]
    assert all(a["state"] != "available" for a in acts.values())
    r = browser.post("/api/vehicle/commands", {"action": "lock"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "action_unavailable"
    assert not [c for c in client_of(browser).calls if c[0] == "lock"]


def test_lock_command_and_result(browser):
    browser.sign_in()
    r = browser.post("/api/vehicle/commands", {"action": "lock"})
    assert r.status_code == 200, r.text
    cid = r.json()["command_id"]
    assert ("lock", TEST_VIN, {}) in client_of(browser).calls
    res = browser.get(f"/api/vehicle/commands/{cid}").json()
    assert res["state"] == "succeeded"
    caps = browser.get("/api/vehicle/capabilities").json()
    assert caps["actions"]["lock"]["reason"].startswith("Confirmed")


def test_failed_command_result_reports_reason(browser):
    browser.sign_in()
    client_of(browser).poll_result = PushResult(False, "15030", None, {}, reason="a door or the tailgate is open")
    cid = browser.post("/api/vehicle/commands", {"action": "lock"}).json()["command_id"]
    res = browser.get(f"/api/vehicle/commands/{cid}").json()
    assert res["state"] == "failed" and "door" in res["detail"]


def test_executing_result(browser):
    browser.sign_in()
    client_of(browser).poll_result = None
    cid = browser.post("/api/vehicle/commands", {"action": "lock"}).json()["command_id"]
    assert browser.get(f"/api/vehicle/commands/{cid}").json()["state"] == "executing"


def test_consequential_command_requires_confirmation(browser):
    browser.sign_in()
    r = browser.post("/api/vehicle/commands", {"action": "unlock"})
    assert r.status_code == 428 and r.json()["error"]["code"] == "confirmation_required"
    assert not [c for c in client_of(browser).calls if c[0] == "unlock"]
    r = browser.post("/api/vehicle/commands", {"action": "unlock", "confirmed": True})
    assert r.status_code == 200


def test_climate_parameters_validated(browser):
    browser.sign_in()
    bad = [{"temperature": 35, "minutes": 15}, {"temperature": 22, "minutes": 90},
           {"temperature": "hot", "minutes": 15}, {"temperature": True, "minutes": 15},
           {"temperature": 22, "minutes": 15, "extra": 1}]
    for params in bad:
        r = browser.post("/api/vehicle/commands", {"action": "climate_on", "params": params, "confirmed": True})
        assert r.status_code == 422, params
    assert not [c for c in client_of(browser).calls if c[0] == "climate_on"]
    r = browser.post("/api/vehicle/commands", {"action": "climate_on", "confirmed": True,
                                               "params": {"temperature": 22.2, "minutes": 15}})
    assert r.status_code == 200
    assert ("climate_on", TEST_VIN, {"temperature": 22.0, "minutes": 15}) in client_of(browser).calls


def test_fan_speed_limited_to_vehicle_range(browser):
    browser.sign_in()
    r = browser.post("/api/vehicle/commands", {"action": "climate_fan", "confirmed": True,
                                               "params": {"temperature": 24, "minutes": 10, "fan_speed": 9}})
    assert r.status_code == 422      # an Aion UT lists remote fan speeds 1–7
    r = browser.post("/api/vehicle/commands", {"action": "climate_fan", "confirmed": True,
                                               "params": {"temperature": 24, "minutes": 10, "fan_speed": 3}})
    assert r.status_code == 200


def test_unknown_action_refused(browser):
    browser.sign_in()
    for action in ("horn", "power-on", "vehicle-power-off", "__init__"):
        r = browser.post("/api/vehicle/commands", {"action": action, "confirmed": True})
        assert r.status_code == 400


def test_no_command_sent_during_login_or_reads(browser):
    browser.sign_in()
    browser.get("/api/vehicle/status?refresh=true")
    browser.get("/api/vehicle/capabilities")
    browser.post("/api/reconnect")
    read_only = {"start_captcha", "request_sms", "login_sms", "list_vehicles", "get_control_capabilities",
                 "get_status"}
    assert {c[0] for c in client_of(browser).calls} <= read_only


def test_logout_clears_session(browser):
    browser.sign_in()
    r = browser.post("/api/auth/logout")
    assert r.status_code == 200
    assert "aion_sid" in r.headers.get("set-cookie", "")
    assert browser.c.cookies.get("aion_sid") is None
    s = browser.get("/api/session").json()
    assert s["authenticated"] is False
