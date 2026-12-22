"""Charging schedule, saved times and departure plans. Simulated GAC replies only."""
from __future__ import annotations

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app._vendor.gac_connect.errors import ResponseError
from app.services import command_policy, probe

from .conftest import SAMPLE_REPORT, FakeClient
from .test_multivehicle import _send

MANILA = ZoneInfo("Asia/Manila")


def test_schedule_is_confirmed_and_sent_as_chosen(browser):
    browser.sign_in()
    params = {"start": "22:00", "stop": "06:00", "weekly": 31, "until_soc": False}
    r = browser.post("/api/vehicle/commands", {"action": "charge_schedule", "params": params})
    assert r.status_code == 428
    assert FakeClient.instances[-1].calls[-1][0] != "set_charge_window"
    assert _send(browser, "charge_schedule", params).status_code == 200
    name, _, kw = FakeClient.instances[-1].calls[-1]
    assert name == "set_charge_window"
    assert kw == {"start": "22:00", "stop": "06:00", "weekly": 31, "until_soc": False}


def test_schedule_to_the_charge_limit_has_no_stop_time(browser):
    browser.sign_in()
    assert _send(browser, "charge_schedule", {"start": "23:30", "weekly": 127, "until_soc": True}).status_code == 200
    assert FakeClient.instances[-1].calls[-1][2] == {"start": "23:30", "stop": None, "weekly": 127, "until_soc": True}


@pytest.mark.parametrize("params", [
    {}, {"start": "22:00"}, {"start": "25:00", "stop": "06:00"}, {"start": "22:00", "stop": "22:00"},
    {"start": "22:00", "stop": "06:00", "weekly": 128}, {"start": "22:00", "stop": "06:00", "weekly": True},
    {"start": "22:00", "stop": "06:00", "until_soc": True}, {"start": "22:00", "stop": "06:00", "amps": 8},
    {"start": "22:00", "stop": "06:00", "until_soc": "yes"},
])
def test_bad_schedules_are_refused_and_never_sent(browser, params):
    browser.sign_in()
    assert _send(browser, "charge_schedule", params).status_code == 422
    assert all(c[0] != "set_charge_window" for c in FakeClient.instances[-1].calls)


def test_one_time_window_that_is_about_to_end_is_refused():
    kw = {"start": "22:00", "stop": "06:00", "weekly": 0, "until_soc": False}
    command_policy.check_window(kw, MANILA, now=datetime(2026, 12, 22, 23, 0, tzinfo=MANILA))
    with pytest.raises(ValueError, match="later stop time"):
        command_policy.check_window(kw, MANILA, now=datetime(2026, 12, 23, 5, 59, 50, tzinfo=MANILA))


def test_saved_times_come_from_the_car(browser):
    browser.sign_in()
    st = browser.get("/api/vehicle/status?refresh=true").json()["charging"]
    assert st["window_start"] is None and st["window_stop"] is None and st["window_weekly"] is None
    report = copy.deepcopy(SAMPLE_REPORT)
    report["chargingAccessors"][0].update({
        "chargingMode": 2, "chargingEndType": 0, "weeklyReservation": 31,
        "dailyReservationStartTime": 22 * 3_600_000, "dailyReservationStopTime": 30 * 3_600_000})
    FakeClient.instances[-1].report = report
    s = next(iter(browser.c.app.state.sessions._sessions.values()))
    s.last_status_at = None
    st = browser.get("/api/vehicle/status?refresh=true").json()["charging"]
    assert (st["window_start"], st["window_stop"], st["window_weekly"]) == ("22:00", "06:00", 31)
    assert st["mode"] == "loop" and st["window_until_soc"] is False


def test_departure_plans_are_read_only_and_never_sign_out(browser):
    browser.sign_in()
    fake = FakeClient.instances[-1]
    fake.plans = {"configs": [{"configName": "Work", "leaveTime": 27000, "weeklyReservation": 31, "active": 1,
                               "customFeatureId": "secret-id"}]}
    r = browser.get("/api/vehicle/departure-plans")
    assert r.json()["items"] == [{"name": "Work", "leave_time": "07:30", "repeats": True, "active": True}]
    assert "secret-id" not in r.text
    browser.get("/api/vehicle/departure-plans")
    assert sum(c[0] == "get_departure_plans" for c in fake.calls) == 1   # cached
    s = next(iter(browser.c.app.state.sessions._sessions.values()))
    s.plans_cache = None
    fake.plans = ResponseError("refused")
    body = browser.get("/api/vehicle/departure-plans").json()
    assert body["available"] is False and body["items"] == [] and body["reason"]
    assert browser.get("/api/session").json()["authenticated"] is True


def test_unrecognised_departure_plans_are_not_shown_as_none():
    assert probe.departure_plans_payload([]) == []
    assert probe.departure_plans_payload({"list": []}) == []
    assert probe.departure_plans_payload({"foo": "bar"}) is None
    assert probe.departure_plans_payload([{"x": 1}]) is None
    odd = probe.departure_plans_payload([{"configName": "A", "leaveTime": 99999, "active": 7}])
    assert odd == [{"name": "A", "leave_time": None, "repeats": None, "active": None}]
