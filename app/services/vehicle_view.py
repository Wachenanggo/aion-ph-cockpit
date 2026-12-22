"""Turns the library's decoded VehicleStatus into the dashboard's JSON.

Rules:
* A value the car did not report is ``null``; the UI shows "Unavailable".
* Where the capability list or model evidence says a feature is absent, the
  section carries ``"supported": false`` and the UI shows "Not supported".
* Nothing is invented, interpolated or defaulted.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from .._vendor.gac_connect.capabilities import Capabilities, Support
from .._vendor.gac_connect.models import ChargingMode, Vehicle, VehicleStatus, doors_locked


def vehicle_id(secret: str, vin: str) -> str:
    return hmac.new(secret.encode(), vin.encode(), hashlib.sha256).hexdigest()[:20]


def mask_vin(vin: str) -> str:
    vin = vin.strip()
    return f"{vin[:3]}{'•' * max(0, len(vin) - 7)}{vin[-4:]}" if len(vin) > 7 else "•" * len(vin)


def vehicle_summary(secret: str, v: Vehicle) -> dict[str, Any]:
    return {
        "id": vehicle_id(secret, v.vin),
        "vin_masked": mask_vin(v.vin),
        "model": v.model,
        "plate": v.plate,
        "color": v.color,
        "default": v.default,
    }


def _support(caps: Capabilities | None, feature: str) -> str:
    if caps is None:
        return "unknown"
    return caps.feature(feature).state.value


def _charging_state(s: VehicleStatus) -> str | None:
    if s.charging is True:
        return "charging"
    if s.plugged_in is True and s.charging is False:
        return "plugged_in_not_charging"
    if s.plugged_in is False:
        return "not_plugged_in"
    if s.charging is False:
        return "not_charging"
    return None


def _mode(mode: ChargingMode | None) -> str | None:
    return None if mode is None else mode.name.lower()


NOT_EXPOSED = {"available": False, "reason": "The GAC integration does not expose this."}


def reading_point(status: VehicleStatus, fetched_at: float) -> dict[str, Any]:
    """One live reading kept for this session's range chart. Holds no location or identifiers."""
    return {
        "fetched_at": int(fetched_at * 1000),
        "vehicle_updated_at": status.updated_ms,
        "soc_percent": status.soc,
        "range_km": status.range_km,
        "odometer_km": status.odometer_km,
        "trip_consumption_kwh_100km": status.trip_consumption_kwh_100km,
        "battery_temp_c": status.battery_temp_c,
        "charging": status.charging,
        "charge_power_kw": status.charge_power_kw,
    }


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def projected_full_range(range_km: Any, soc: Any) -> dict[str, Any]:
    """Scale the car's own range figure to 100 % SOC. A labelled estimate, never shown as the car's figure.

    Below 10 % SOC the scaling magnifies rounding too much to be useful, so no estimate is given.
    """
    if not (_num(range_km) and _num(soc)) or soc < 10 or range_km <= 0:
        return {"km": None, "basis": "car_reported_range_and_soc",
                "reason": "Needs a reported range and SOC of 10 % or more."}
    return {"km": round(range_km / soc * 100), "basis": "car_reported_range_and_soc", "reason": None}


def observed_charge_sessions(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group consecutive readings in which the car said it was charging.

    These are only what this cockpit saw while it was reading the car: not GAC's charge log.
    Energy delivered and AC/DC type are not reported, so they are never filled in.
    """
    sessions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for p in history:
        if p.get("charging") is True:
            powers = [p["charge_power_kw"]] if _num(p.get("charge_power_kw")) else []
            if current is None:
                current = {"started_at": p["fetched_at"], "last_seen_at": p["fetched_at"], "ended_at": None,
                           "start_soc_percent": p.get("soc_percent"), "end_soc_percent": p.get("soc_percent"),
                           "peak_power_kw": max(powers) if powers else None, "readings": 1, "ongoing": True,
                           "charge_type": None, "energy_kwh": None}
                sessions.append(current)
            else:
                current["last_seen_at"] = p["fetched_at"]
                current["readings"] += 1
                if _num(p.get("soc_percent")):
                    current["end_soc_percent"] = p["soc_percent"]
                if powers and (current["peak_power_kw"] is None or powers[0] > current["peak_power_kw"]):
                    current["peak_power_kw"] = powers[0]
        elif current is not None and p.get("charging") is False:
            current["ended_at"] = p["fetched_at"]
            current["ongoing"] = False
            current = None
        # charging is None: the car did not say; the session neither continues nor ends on that reading
    return list(reversed(sessions))   # newest first


def session_summary(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Facts measured across this session's readings, from the car's own odometer and SOC."""
    odo = [p["odometer_km"] for p in history if _num(p.get("odometer_km"))]
    soc = [p["soc_percent"] for p in history if _num(p.get("soc_percent"))]
    return {
        "readings": len(history),
        "first_at": history[0]["fetched_at"] if history else None,
        "last_at": history[-1]["fetched_at"] if history else None,
        "distance_km": round(odo[-1] - odo[0], 1) if len(odo) >= 2 and odo[-1] >= odo[0] else None,
        "soc_change_percent": round(soc[-1] - soc[0], 1) if len(soc) >= 2 else None,
    }


_ENV_SENSORS = (
    # id, label, status field, unit, capability feature
    ("pm25", "PM2.5", "pm25", "µg/m³", "pm25"),
    ("cabin_temp", "Cabin temperature", "cabin_temp_c", "°C", "cabin_temp_c"),
    ("outside_temp", "Outside temperature", "outside_temp_c", "°C", "outside_temp_c"),
    ("circulation", "Air circulation", "ac_cycling_mode", "", None),
    ("sterilisation", "Cabin sterilisation", "sterilisation_on", "", "sterilisation_on"),
)


def environment_sensors(s: VehicleStatus, caps: Capabilities | None, fetched_at: float) -> list[dict[str, Any]]:
    """Each environment reading with its availability, validity, time and source. Never invented.

    The car's report offers no humidity or CO2 field, so none is listed.
    """
    out = []
    for sid, label, field_name, unit, feature in _ENV_SENSORS:
        support = _support(caps, feature) if feature else "unknown"
        value = getattr(s, field_name, None)
        if sid == "circulation":
            value = {1: "recirculate", 2: "fresh"}.get(value) if value else None
        if support == "unsupported":
            availability, value = "unsupported", None
        elif value is None:
            availability = "unreported"
        else:
            availability = "available"
        out.append({
            "id": sid, "label": label, "value": value, "unit": unit,
            # Valid only when the car reported a value the decoder accepted (invalid flags become None).
            "valid": True if availability == "available" else (None if availability == "unsupported" else False),
            "updated_at": s.updated_ms or int(fetched_at * 1000),
            "source": "vehicle_status_report",
            "availability": availability,
            "error": "Sensor unavailable on this vehicle/API profile." if availability == "unsupported"
            else ("The car did not report a valid value." if availability == "unreported" else None),
        })
    return out


def status_payload(status: VehicleStatus, *, caps: Capabilities | None, model: str | None,
                   fetched_at: float, source: str, stale_error: str | None = None,
                   history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    s = status
    locked = doors_locked(s, model)
    tyres = [
        {"position": t.position, "pressure_kpa": t.pressure_kpa, "temperature_c": t.temperature_c}
        for t in s.tyres if t.pressure_kpa is not None or t.temperature_c is not None
    ]
    has_location = s.latitude is not None and s.longitude is not None
    return {
        "source": source,                      # "live" | "cached"
        "fetched_at": int(fetched_at * 1000),  # when this server read it from GAC
        "vehicle_updated_at": s.updated_ms,    # when the car last reported (GAC's clock)
        "age_seconds": max(0, int(time.time() - fetched_at)),
        "stale_error": stale_error,
        "online": s.online,
        "power_on": s.power_on,
        "range": {
            # The figure the car reports. The car's range standard (NEDC/WLTP/DYN) is not exposed.
            "reported_km": s.range_km,
            "standard": None,
            "standard_exposed": False,
            # Labelled estimate: the car's own range scaled to 100 % SOC.
            "projected_full": projected_full_range(s.range_km, s.soc),
        },
        "trips": {
            "trip_consumption_kwh_100km": s.trip_consumption_kwh_100km,
            "trip_a": NOT_EXPOSED,
            "trip_b": NOT_EXPOSED,
            "energy_used_kwh": NOT_EXPOSED,
            "regen_kwh": NOT_EXPOSED,
            "reset_supported": False,
        },
        "history": {
            "points": list(history or []),
            "minimum_for_chart": 2,
            "summary": session_summary(list(history or [])),
        },
        "alerts": {"available": False, "items": [], "reason": "The GAC integration does not expose alerts."},
        "service": {"available": False, "reason": "The GAC integration does not expose service intervals."},
        "battery": {
            "soc_percent": s.soc,
            "range_km": s.range_km,
            "aux_voltage_v": s.aux_voltage,
            "battery_temp_c": s.battery_temp_c,
            "odometer_km": s.odometer_km,
            "trip_consumption_kwh_100km": s.trip_consumption_kwh_100km,
            "conditioning_on": s.battery_precondition_on,
            "health_soh_percent": None,   # never estimated: GAC does not report SOH
        },
        "charging": {
            "state": _charging_state(s),
            "charging": s.charging,
            "plugged_in": s.plugged_in,
            "charge_ended": s.charge_ended,
            "connector_locked": s.charger_locked,
            "current_a": s.charge_current_a,
            "voltage_v": s.charge_voltage_v,
            "power_kw": s.charge_power_kw,
            "estimated_minutes_remaining": s.estimated_charge_minutes,
            "mode": _mode(s.charging_mode),
            # Schedule mode only (free / scheduled / loop). It does not say AC or DC.
            "charge_type": None,
            "session_history": NOT_EXPOSED,
            "observed_sessions": observed_charge_sessions(list(history or [])),
            "window_start": s.charge_window_start,
            "window_stop": s.charge_window_stop,
            "window_weekly": s.charge_weekly,      # Mon=1 … Sun=64
            "window_until_soc": None if s.charge_end_type is None else s.charge_end_type == 1,
        },
        "body": {
            "locked": locked,
            "doors_open": s.door_open,
            "windows_open": s.window_open,
            "tailgate_open": s.hatch_open,
            "hood_open": s.hood_open,
            "doors": {
                "front_left": s.front_left_door_open, "front_right": s.front_right_door_open,
                "rear_left": s.rear_left_door_open, "rear_right": s.rear_right_door_open,
            },
            "windows": {
                "front_left": s.front_left_window_open, "front_right": s.front_right_window_open,
                "rear_left": s.rear_left_window_open, "rear_right": s.rear_right_window_open,
            },
            "sunroof_open": s.sunroof_open,
            "sunroof_supported": _support(caps, "sunroof"),
            "lights_on": s.lights_on,
            "headlights_on": s.headlights_on,
            "hazards_or_indicator_on": s.turn_signal_on,
        },
        "tyres": {
            "supported": "unsupported" if not tyres and _support(caps, "tyre_1_pressure") == "unsupported"
            else ("supported" if tyres else "unknown"),
            "items": tyres,
        },
        "climate": {
            "ac_on": s.ac_on,
            "target_temp_c": s.ac_target_temp_c,
            "fan_strength": s.ac_fan_strength,
            "auto": s.ac_auto_on,
            "compressor_on": s.ac_compressor_on,
            "cabin_temp_c": s.cabin_temp_c,
            "outside_temp_c": s.outside_temp_c,
            "pm25": s.pm25 if _support(caps, "pm25") != "unsupported" else None,
            # cyclingMode 1 = recirculate, 2 = fresh air (Aion UT); other codes are shown as unknown.
            "recirculation": {1: "recirculate", 2: "fresh"}.get(s.ac_cycling_mode) if s.ac_cycling_mode else None,
            "blowing_mode_code": s.ac_blowing_mode,
            "sterilisation_on": s.sterilisation_on,
            "supported": _support(caps, "climate"),
        },
        "seats": [
            {"position": int(seat.position), "ventilation_on": seat.ventilation_on,
             "ventilation_level": seat.ventilation_strength, "heating_level": seat.heating_strength,
             "supported": _support(caps, f"seat_{seat.position}_ventilation")}
            for seat in s.seats if seat.position in ("1", "2", "3", "4")
        ],
        "precondition": {
            "mode": s.battery_precondition_mode,
            "on": s.battery_precondition_on,
            # The library drops negative status codes (such as -1); the meaning of others is uncalibrated.
            "status_code": s.battery_precondition_status,
            "supported": _support(caps, "battery_precondition"),
        },
        "security": {
            "locked": locked,
            "anti_theft_on": s.anti_theft_on,
            "anti_theft_supported": _support(caps, "anti_theft_on"),
        },
        "environment": environment_sensors(s, caps, fetched_at),
        "location": {
            "latitude": s.latitude if has_location else None,
            "longitude": s.longitude if has_location else None,
            "available": has_location,
        },
    }


def capability_payload(caps: Capabilities | None, ranges: dict[str, tuple[int, ...]], source: str) -> dict:
    if caps is None:
        return {"source": source, "features": {}, "ranges": {}}
    interesting = ("climate", "doors", "windows", "tailgate", "sunroof", "lights", "horn", "charge_control",
                   "location", "fridge", "steering_heat", "battery_precondition", "tyre_1_pressure")
    feats = {}
    for name in interesting:
        cap = caps.feature(name)
        feats[name] = {"state": cap.state.value, "source": cap.source}
    return {
        "source": source,
        "features": feats,
        "ranges": {k: list(v) for k, v in ranges.items()},
        "note": "Read-only telemetry never proves that a remote command works.",
        "supported_value": Support.SUPPORTED.value,
    }
