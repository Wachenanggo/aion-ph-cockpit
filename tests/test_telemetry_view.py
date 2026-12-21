"""Normalised telemetry for the redesigned dashboard: range, trips, history, and explicit unavailable states.

Every value asserted here is either read from the (fake) GAC report or is an explicit
"not exposed" marker. Nothing is estimated.
"""
from __future__ import annotations

import copy

import pytest

from app._vendor.gac_connect.models import VehicleStatus
from app.security.sessions import AppSession
from app.services.vehicle_view import (
    observed_charge_sessions,
    projected_full_range,
    reading_point,
    session_summary,
    status_payload,
)

from .conftest import SAMPLE_REPORT


def _live(browser, report: dict | None = None):
    """Force one live GAC read (the 30-second cache would otherwise answer)."""
    from tests.conftest import FakeClient

    fake = FakeClient.instances[-1]
    if report is not None:
        fake.report = report
    app_session = next(iter(browser.c.app.state.sessions._sessions.values()))
    app_session.last_status_at = 0.0
    return browser.get("/api/vehicle/status?refresh=true").json()


def _report(soc: float, odo: float, updated: int = 1) -> dict:
    r = copy.deepcopy(SAMPLE_REPORT)
    r["drivingOverviewAccessors"] = [{"remainElectricityPercentage": soc, "remainVoyageCourse": 300,
                                      "totalVoyageCourse": odo}]
    return r


def test_history_records_live_readings_and_keeps_order(browser):
    browser.sign_in()
    _live(browser, _report(0.70, 8000))
    st = _live(browser, _report(0.69, 8010))
    pts = st["history"]["points"]
    assert [p["soc_percent"] for p in pts] == [70.0, 69.0]
    assert pts[0]["odometer_km"] == 8000 and pts[1]["odometer_km"] == 8010
    assert st["history"]["minimum_for_chart"] == 2


def test_identical_reading_is_not_duplicated():
    s = AppSession(id="x", csrf="y")
    point = {"vehicle_updated_at": 5, "soc_percent": 70.0, "range_km": 300, "odometer_km": 8000}
    s.add_reading(point)
    s.add_reading(dict(point))
    assert len(s.history) == 1
    s.add_reading(dict(point, vehicle_updated_at=6))   # the car reported again: a new reading
    assert len(s.history) == 2


def test_history_is_empty_before_any_live_read(browser):
    browser.sign_in()
    s = next(iter(browser.c.app.state.sessions._sessions.values()))
    assert s.history == []


def test_history_cleared_when_vehicle_selected(browser):
    browser.sign_in()
    _live(browser, _report(0.70, 8000))
    s: AppSession = next(iter(browser.c.app.state.sessions._sessions.values()))
    assert s.history
    vid = next(iter(s.vehicles))
    assert browser.post("/api/vehicles/select", {"vehicle_id": vid}).status_code == 200
    assert s.history == []


def test_history_is_capped(browser):
    browser.sign_in()
    s: AppSession = next(iter(browser.c.app.state.sessions._sessions.values()))
    for i in range(150):
        s.add_reading({"vehicle_updated_at": i, "soc_percent": 50.0, "range_km": 100, "odometer_km": i})
    assert len(s.history) == 120 and s.history[-1]["vehicle_updated_at"] == 149


def test_history_points_hold_no_location_or_identifiers(browser):
    browser.sign_in()
    st = _live(browser)
    text = repr(st["history"])
    for forbidden in ("latitude", "longitude", "vin", "plate", "14.5547", "121.0244"):
        assert forbidden not in text


def test_range_is_reported_not_recalculated(browser):
    browser.sign_in()
    st = _live(browser)
    rng = st["range"]
    assert (rng["reported_km"], rng["standard"], rng["standard_exposed"]) == (296, None, False)
    assert st["battery"]["range_km"] == 296
    # The projection is a separate, labelled estimate; the reported figure is untouched.
    assert rng["projected_full"]["basis"] == "car_reported_range_and_soc"


def test_trips_a_b_and_reset_are_marked_not_exposed(browser):
    browser.sign_in()
    st = _live(browser)
    trips = st["trips"]
    assert trips["trip_a"]["available"] is False and trips["trip_b"]["available"] is False
    assert trips["energy_used_kwh"]["available"] is False and trips["regen_kwh"]["available"] is False
    assert trips["reset_supported"] is False
    assert trips["trip_consumption_kwh_100km"] is None  # absent from the fixture report, not zero


def test_alerts_service_and_charge_sessions_not_invented(browser):
    browser.sign_in()
    st = _live(browser)
    assert st["alerts"] == {"available": False, "items": [],
                            "reason": "The GAC integration does not expose alerts."}
    assert st["service"]["available"] is False
    assert st["charging"]["charge_type"] is None          # AC/DC is not reported, only schedule mode
    assert st["charging"]["session_history"]["available"] is False


def test_unavailable_values_stay_null_in_history(browser):
    browser.sign_in()
    st = _live(browser, {"drivingOverviewAccessors": [{"remainElectricityPercentage": 0.5}]})
    p = st["history"]["points"][-1]
    assert p["soc_percent"] == 50.0 and p["range_km"] is None and p["odometer_km"] is None


def test_reading_point_and_payload_handle_empty_status():
    st = VehicleStatus.from_results({}, online=None, updated_ms=None)
    point = reading_point(st, 1_700_000_000.0)
    assert point["soc_percent"] is None and point["vehicle_updated_at"] is None
    payload = status_payload(st, caps=None, model="AION UT", fetched_at=1_700_000_000.0, source="live",
                             history=[point])
    assert payload["range"]["reported_km"] is None
    assert payload["history"]["points"] == [point]
    assert payload["trips"]["trip_a"]["available"] is False


@pytest.mark.parametrize("soc", [0.0, 0.5, 1.0])
def test_add_reading_keeps_values_as_given(soc):
    s = AppSession(id="x", csrf="y")
    s.add_reading({"vehicle_updated_at": 1, "soc_percent": soc * 100, "range_km": None, "odometer_km": None})
    assert s.history[0]["soc_percent"] == soc * 100


def _pt(t, soc=None, charging=None, power=None, odo=None):
    return {"fetched_at": t, "soc_percent": soc, "charging": charging, "charge_power_kw": power, "odometer_km": odo}


def test_projected_full_range_is_a_plain_scaling_or_nothing():
    assert projected_full_range(200, 50)["km"] == 400
    assert projected_full_range(200, 5)["km"] is None          # too low to scale honestly
    assert projected_full_range(None, 50)["km"] is None
    assert projected_full_range(200, None)["km"] is None
    assert projected_full_range(True, 50)["km"] is None        # bools are not numbers


def test_observed_charge_sessions_group_consecutive_charging_readings():
    hist = [_pt(1, 40, False), _pt(2, 41, True, 6.6), _pt(3, 50, True, 7.0), _pt(4, None, None),
            _pt(5, 60, True, 6.9), _pt(6, 61, False), _pt(7, 61, True, None)]
    sessions = observed_charge_sessions(hist)
    assert len(sessions) == 2
    newest, older = sessions
    assert newest["ongoing"] is True and newest["started_at"] == 7 and newest["peak_power_kw"] is None
    assert older["start_soc_percent"] == 41 and older["end_soc_percent"] == 60
    assert older["started_at"] == 2 and older["last_seen_at"] == 5 and older["ended_at"] == 6
    assert older["peak_power_kw"] == 7.0 and older["readings"] == 3 and older["ongoing"] is False
    # Never invented: the car reports neither energy delivered nor AC/DC.
    assert older["energy_kwh"] is None and older["charge_type"] is None


def test_no_sessions_without_a_charging_reading():
    assert observed_charge_sessions([_pt(1, 50, False), _pt(2, 50, None)]) == []
    assert observed_charge_sessions([]) == []


def test_session_summary_uses_odometer_and_soc_only():
    s = session_summary([_pt(1, 70, odo=8000), _pt(2, None, odo=None), _pt(3, 64.5, odo=8032.4)])
    assert s == {"readings": 3, "first_at": 1, "last_at": 3, "distance_km": 32.4, "soc_change_percent": -5.5}
    one = session_summary([_pt(1, 70, odo=8000)])
    assert one["distance_km"] is None and one["soc_change_percent"] is None
    assert session_summary([])["first_at"] is None


def test_status_payload_carries_observed_sessions_and_summary(browser):
    browser.sign_in()
    st = _live(browser, _report(0.70, 8000))
    assert "observed_sessions" in st["charging"]
    assert st["history"]["summary"]["readings"] == len(st["history"]["points"])
    assert "charging" in st["history"]["points"][-1]
