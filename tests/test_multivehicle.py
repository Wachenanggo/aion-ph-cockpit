"""Vehicle profiles, detection, the capability registry and the new remote actions."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app._vendor.gac_connect.capabilities import equipment_from_capabilities, ranges_from_capabilities
from app._vendor.gac_connect.errors import AccountSessionEnded
from app.services import feature_registry, profiles
from tests.conftest import SAMPLE_REPORT, FakeClient

ROOT = Path(__file__).resolve().parent.parent
UT_CAPS = json.loads((ROOT / "tests/fixtures/ut_capabilities.json").read_text())


# ---------- profiles and detection ----------

def test_three_ph_profiles_load_with_distinct_images():
    loaded = profiles.load_profiles()
    assert list(loaded) == ["aion_ut_ph", "aion_v_elite_ph", "aion_v_premium_ph"]
    images = {p["image"] for p in loaded.values()}
    assert len(images) == 3
    for image in images:
        assert (ROOT / "app" / image.lstrip("/")).is_file(), image
    for p in loaded.values():
        assert p["market"] == "PH"
        for item in p["equipment"].values():
            assert item["fitted"] in (True, False, None) and item["source"]


def test_aion_v_profiles_are_not_copies_of_the_ut():
    loaded = profiles.load_profiles()
    ut, elite, premium = loaded["aion_ut_ph"], loaded["aion_v_elite_ph"], loaded["aion_v_premium_ph"]
    assert ut["equipment"]["sunroof"]["fitted"] is False and elite["equipment"]["sunroof"]["fitted"] is True
    assert elite["equipment"]["massage_seats"]["fitted"] is False
    assert premium["equipment"]["massage_seats"]["fitted"] is True
    # Unverified items stay unverified instead of borrowing the UT's answer.
    assert elite["equipment"]["pm25_sensor"] == {"fitted": None, "source": "specification_unverified"}


@pytest.mark.parametrize("model,expected,confidence", [
    ("AION UT", "aion_ut_ph", "model_and_variant"),
    ("Aion UT 2025", "aion_ut_ph", "model_and_variant"),
    ("AION V", None, "model_only"),
    ("AION V Premium", "aion_v_premium_ph", "model_and_variant"),
    ("Aion V Elite", "aion_v_elite_ph", "model_and_variant"),
    ("AION Y Plus", None, "none"),
    (None, None, "none"),
])
def test_detection_uses_only_the_reported_model(model, expected, confidence):
    d = profiles.detect(model)
    assert d["profile"] == expected and d["confidence"] == confidence
    if expected is None:
        assert profiles.MANUAL_MESSAGE in d["message"]


# ---------- capability parsing ----------

def _stringify(data):
    """The same list with every integer sent as a string and every min/max as a float."""
    if isinstance(data, list):
        return [_stringify(v) for v in data]
    if isinstance(data, dict):
        return {k: (float(v) if k.startswith(("min", "max")) and type(v) is int else
                    str(v) if type(v) is int else _stringify(v)) for k, v in data.items()}
    return data


def test_fan_speeds_survive_string_and_float_numbers():
    odd = _stringify(UT_CAPS)
    assert "fan_speeds" not in ranges_from_capabilities(odd)        # the strict parser alone drops them
    fixed = feature_registry.normalize_capabilities(odd)
    assert ranges_from_capabilities(fixed) == ranges_from_capabilities(UT_CAPS)
    assert equipment_from_capabilities(fixed) == equipment_from_capabilities(UT_CAPS)


def _registry(profile_id="aion_ut_ph", caps=UT_CAPS):
    from app._vendor.gac_connect.capabilities import Capabilities
    from app.services import command_policy
    c = Capabilities("AION UT")
    c.observe_equipment(equipment_from_capabilities(caps), replace=True)
    ranges = ranges_from_capabilities(caps)
    actions = {n: command_policy.availability(a, c, ranges) for n, a in command_policy.ACTIONS.items()}
    return feature_registry.build(caps, actions, profiles.get_profile(profile_id))["features"]


def test_ut_registry_matches_its_capability_list():
    f = _registry()
    for fid in ("fan_speed", "airflow", "circulation", "compressor", "auto_mode", "temperature", "horn", "flash",
                "tailgate", "seat_1_ventilation", "seat_2_ventilation", "precondition", "charger_lock"):
        assert f[fid]["state"] == "control_available", fid
    for fid in ("seat_3_ventilation", "seat_4_ventilation", "sunroof", "pm25", "hazard", "charge_current_limit",
                "seat_1_heating", "front_defrost"):
        assert f[fid]["state"] == "unsupported", fid
    assert f["charge_current"]["state"] == "read_only" and f["charge_current"]["read"]["level"] == 1
    assert f["charge_voltage"]["state"] == "read_only"
    assert f["locator"]["state"] == "read_only" and f["locator"]["control"]["state"] == "no_command"
    assert f["anti_theft"]["state"] == "read_only"


def test_precondition_modes_are_not_truncated():
    modes = _registry()["precondition"]["modes"]
    assert [m["code"] for m in modes] == [0, 1, 2, 3]
    assert [m["sendable"] for m in modes] == [True, True, False, False]


def test_charging_modes_and_climate_codes_are_listed():
    f = _registry()
    assert f["charge_schedule"]["modes"] == [0, 1, 2, 3]
    assert f["airflow"]["codes"] == [0, 1, 2, 3, 4] and f["circulation"]["codes"] == [0, 1, 2, 3]


def test_without_a_capability_list_the_profile_only_describes_equipment():
    f = _registry("aion_v_premium_ph", caps=None)
    assert all(feat["state"] != "control_available" for feat in f.values())
    assert f["sunroof"]["state"] == "supported" and f["sunroof"]["physical"]["state"] == "fitted"
    assert f["massage"]["state"] == "supported"
    assert f["seat_1_heating"]["state"] == "specification_unverified"
    assert f["hazard"]["state"] == "unsupported"
    elite = _registry("aion_v_elite_ph", caps=None)
    assert elite["massage"]["state"] == "unsupported"


# ---------- API ----------

def test_features_endpoint_detects_the_ut_and_accepts_a_manual_choice(browser):
    browser.sign_in()
    body = browser.get("/api/vehicle/features").json()
    assert body["selection"] == "detected" and body["profile"]["id"] == "aion_ut_ph"
    assert body["features"]["fan_speed"]["state"] == "control_available"
    manual = browser.get("/api/vehicle/features?profile=aion_v_premium_ph").json()
    assert manual["selection"] == "manual" and manual["profile"]["id"] == "aion_v_premium_ph"
    # Remote control still follows the car, not the chosen profile.
    assert manual["features"]["sunroof"]["control"]["state"] != "available"
    assert browser.get("/api/vehicle/features?profile=nope").status_code == 422


def test_features_endpoint_needs_a_session(browser):
    assert browser.get("/api/vehicle/features").status_code == 401


def _send(browser, action, params=None, confirmed=True):
    return browser.post("/api/vehicle/commands", json={"action": action, "params": params, "confirmed": confirmed})


def test_horn_needs_confirmation_then_sends_the_catalog_command(browser):
    browser.sign_in()
    assert _send(browser, "horn_on", confirmed=False).status_code == 428
    r = _send(browser, "horn_on")
    assert r.status_code == 200, r.text
    assert any(c[0] == "horn-on" for c in FakeClient.instances[-1].calls)


def test_flash_and_tailgate_use_their_catalog_commands(browser):
    browser.sign_in()
    for action, command in (("flash_on", "flash-on"), ("tailgate_open", "tailgate-open")):
        r = _send(browser, action)
        assert r.status_code == 200, r.text
        assert FakeClient.instances[-1].calls[-1][0] == command


def test_hazard_and_unsupported_seats_cannot_be_sent(browser):
    browser.sign_in()
    assert _send(browser, "hazard_on").status_code == 400            # no such action exists
    assert _send(browser, "seat_3_ventilation", {"level": 1}).status_code == 409
    assert _send(browser, "sunroof_open").status_code == 409


def test_seat_ventilation_levels_follow_the_car(browser):
    browser.sign_in()
    r = _send(browser, "seat_2_ventilation", {"level": 3})
    assert r.status_code == 200, r.text
    assert FakeClient.instances[-1].calls[-1] == ("set_seat_ventilation_level", FakeClient.instances[-1].calls[-1][1],
                                                  {"seat": 2, "level": 3})
    assert _send(browser, "seat_1_ventilation", {"level": 4}).status_code == 422


def test_manual_climate_validates_airflow_and_circulation(browser):
    browser.sign_in()
    params = {"temperature": 23, "minutes": 10, "cycling_mode": 1, "blowing_mode": 2, "compressor": False}
    r = _send(browser, "climate_manual", params)
    assert r.status_code == 200, r.text
    name, _, kw = FakeClient.instances[-1].calls[-1]
    assert name == "climate_manual_on" and kw["cycling_mode"] == 1 and kw["blowing_mode"] == 2
    assert kw["compressor"] is False and kw["fan_speed"] is None
    assert _send(browser, "climate_manual", dict(params, blowing_mode=9)).status_code == 422
    assert _send(browser, "climate_manual", dict(params, compressor="no")).status_code == 422


def test_precondition_and_charging_actions(browser):
    browser.sign_in()
    for action, call in (("precondition_on", "battery-precondition"), ("charger_unlock", "charger-unlock"),
                         ("charge_now", "charge_now")):
        r = _send(browser, action)
        assert r.status_code == 200, r.text
        assert FakeClient.instances[-1].calls[-1][0] == call
    assert _send(browser, "charge_limit", {"amps": 8}).status_code == 400   # no such action


def test_alerts_report_an_ended_session_instead_of_an_empty_list(browser):
    browser.sign_in()
    fake = FakeClient.instances[-1]
    fake.alarms = {"list": []}
    assert browser.get("/api/vehicle/alerts").json()["state"] == "ok"
    s = next(iter(browser.c.app.state.sessions._sessions.values()))
    s.alerts_cache = None
    fake.alarms_error = AccountSessionEnded("ended")
    body = browser.get("/api/vehicle/alerts").json()
    assert body["state"] == "session_expired" and body["available"] is False and body["items"] == []
    assert "Sign in again" in body["reason"]
    assert s.alerts_cache is None


def test_pm25_zero_from_an_unsupported_sensor_is_not_clean_air(browser):
    browser.sign_in()
    report = copy.deepcopy(SAMPLE_REPORT)
    report["environmentAccessors"] = [{"temperatureInsideCar": 31, "temperatureOutsideCar": 33, "pm25": 0}]
    FakeClient.instances[-1].report = report
    st = browser.get("/api/vehicle/status?refresh=true").json()
    assert st["climate"]["pm25"] is None
    pm = next(x for x in st["environment"] if x["id"] == "pm25")
    assert pm["availability"] == "unsupported" and pm["value"] is None
    assert pm["error"] == "Sensor unavailable on this vehicle/API profile."
    cabin = next(x for x in st["environment"] if x["id"] == "cabin_temp")
    assert cabin["availability"] == "available" and cabin["valid"] is True and cabin["unit"] == "°C"
    assert {"seats", "precondition", "security"} <= set(st)


def test_more_than_ten_commands_and_stops_are_not_refused(browser):
    browser.sign_in()
    for i in range(24):
        r = _send(browser, "flash_off" if i % 2 else "flash_on", confirmed=i % 2 == 0)
        assert r.status_code == 200, (i, r.text)
    calls = [c[0] for c in FakeClient.instances[-1].calls]
    assert calls.count("flash-on") == 12 and calls.count("flash-off") == 12


def test_command_answer_carries_the_code_and_is_logged(browser, caplog):
    from app._vendor.gac_connect.push import PushResult
    browser.sign_in()
    caplog.set_level("INFO", logger="app.services.gac_service")
    FakeClient.instances[-1].poll_result = PushResult(False, "15030", None, {}, reason="a door is open")
    cid = _send(browser, "horn_on").json()["command_id"]
    body = browser.get(f"/api/vehicle/commands/{cid}").json()
    assert body["state"] == "failed" and body["code"] == "15030"
    assert "command horn_on result: failed (code 15030" in caplog.text
    assert FakeClient.instances[-1].calls[-1][1] not in caplog.text          # never the VIN
    assert browser.get(f"/api/vehicle/commands/{cid}").json()["code"] == "15030"
