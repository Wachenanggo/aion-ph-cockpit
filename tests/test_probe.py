"""The read-only probe: raw report and capability list, sanitized on the server; the alert list."""
from __future__ import annotations

import copy
import json

from app._vendor.gac_connect.errors import AccountSessionEnded
from app.services.probe import REDACTED, report_outline, sanitize

from .conftest import SAMPLE_REPORT, TEST_VIN, FakeClient


def test_sanitize_redacts_identifiers_credentials_and_position():
    data = {"vin": TEST_VIN, "latitude": 14.5, "positionAccessors": [{"longitude": 121.0, "altitude": 12}],
            "note": f"car {TEST_VIN} owner +639171234567 or 09171234567",
            "accessToken": "abc", "blob": "x" * 40, "userId": 7, "plateNo": "NBC 1234",
            "chargingAccessors": [{"chargingCurrent": 16, "signalCode": 3}]}
    out = sanitize(data)
    assert out["vin"] == REDACTED and out["latitude"] == REDACTED and out["accessToken"] == REDACTED
    assert out["positionAccessors"][0]["longitude"] == REDACTED and out["positionAccessors"][0]["altitude"] == 12
    assert out["userId"] == REDACTED and out["plateNo"] == REDACTED
    assert TEST_VIN not in out["note"] and "9171234567" not in out["note"]
    assert out["blob"] == "<TOKEN>"
    assert out["chargingAccessors"][0] == {"chargingCurrent": 16, "signalCode": 3}   # telemetry kept


def test_sanitize_bounds_depth_and_size():
    deep: dict = {}
    node = deep
    for _ in range(30):
        node["a"] = {}
        node = node["a"]
    assert "[too deep]" in json.dumps(sanitize(deep))
    assert len(sanitize(list(range(1000)))) == 200


def test_outline_lists_accessors_and_fields():
    outline = {o["accessor"]: o for o in report_outline(SAMPLE_REPORT)}
    assert outline["doorAccessors"]["items"] == 4
    assert outline["chargingAccessors"]["fields"] == ["chargingCurrent", "chargingStatus", "chargingVoltage",
                                                      "estimatedChargedDuration"]


def test_raw_endpoint_returns_whole_report_without_identifiers(browser):
    browser.sign_in()
    report = copy.deepcopy(SAMPLE_REPORT)
    report["tripAccessors"] = [{"tripA": 126.8, "tripB": 382.4}]     # a field the app does not decode
    FakeClient.instances[-1].report = report
    r = browser.get("/api/vehicle/raw")
    assert r.status_code == 200
    body = r.json()
    assert body["report"]["tripAccessors"] == [{"tripA": 126.8, "tripB": 382.4}]
    text = json.dumps(body)
    for forbidden in (TEST_VIN, "14.5547", "121.0244"):
        assert forbidden not in text
    assert any(o["accessor"] == "tripAccessors" for o in body["outline"])


def test_raw_capabilities_endpoint(browser):
    browser.sign_in()
    r = browser.get("/api/vehicle/raw/capabilities")
    assert r.status_code == 200 and r.json()["available"] is True
    assert TEST_VIN not in r.text


def test_alerts_are_parsed_and_cached(browser):
    browser.sign_in()
    fake = FakeClient.instances[-1]
    content = json.dumps({"alarmStatus": [{"alarmSource": 203, "alarms": [{"alarmObject": 0, "alarmReason": 2}]}]})
    fake.alarms = {"list": [{"alarmId": "a1", "vin": TEST_VIN, "createTime": "2026-12-19T08:30:00Z",
                             "alarmContent": content}]}
    first = browser.get("/api/vehicle/alerts").json()
    assert first["available"] is True
    assert first["items"] == [{"time": "2026-12-19T08:30:00+00:00", "type": "low_12v_battery",
                               "title": "12 V battery low", "message": None, "code": "203/0/2"}]
    assert TEST_VIN not in json.dumps(first)
    browser.get("/api/vehicle/alerts")
    assert sum(1 for c in fake.calls if c[0] == "get_alarms") == 1     # cached, within GAC's budget


def test_alert_failure_is_reported_not_a_sign_out(browser):
    browser.sign_in()
    FakeClient.instances[-1].alarms_error = AccountSessionEnded("account session ended")
    body = browser.get("/api/vehicle/alerts").json()
    assert body["available"] is False and body["items"] == [] and body["reason"]
    assert browser.get("/api/vehicle/status").status_code == 200       # still signed in


def test_probe_endpoints_need_a_session(browser):
    for path in ("/api/vehicle/raw", "/api/vehicle/raw/capabilities", "/api/vehicle/alerts"):
        assert browser.get(path).status_code == 401, path


def test_probe_has_no_write_route(browser):
    browser.sign_in()
    for path in ("/api/vehicle/raw", "/api/vehicle/raw/capabilities", "/api/vehicle/alerts"):
        assert browser.c.post(path, json={}).status_code == 405, path


def test_recirculation_is_decoded_from_cycling_mode(browser):
    browser.sign_in()
    report = copy.deepcopy(SAMPLE_REPORT)
    report["airConditionAccessors"] = [{"cyclingMode": 1, "temperature": 24}]
    FakeClient.instances[-1].report = report
    s = next(iter(browser.c.app.state.sessions._sessions.values()))
    s.last_status_at = 0.0
    assert browser.get("/api/vehicle/status?refresh=true").json()["climate"]["recirculation"] == "recirculate"
