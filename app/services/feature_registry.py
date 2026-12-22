"""Capability registry: one answer per feature, built from evidence, never from the model name alone.

Three questions are kept apart for every feature:

* physical — is the equipment fitted? (vehicle profile: a capability capture or the PH spec)
* read     — can the API read it?      (the car's capability list: level 1 or 3)
* control  — can the API change it?    (a library command exists AND the car lists control
                                        AND this app's command policy offers it)

The overall state is one of: control_available, read_only, supported, unsupported,
specification_unverified, unknown. Capability levels come from the car's own list,
where 0 is none, 1 read, 2 control and 3 read and control.
"""
from __future__ import annotations

import math
import re
from typing import Any

_NUMERIC_KEY = re.compile(r"(Capability$|^min[A-Z]|^max[A-Z]|^(seat|tyre|hatch|door|window|light|engine)$)")
_LIST_KEY = re.compile(r"^support[A-Z]")


def _as_int(value: Any) -> Any:
    """7, 7.0 and "7" all become 7; anything else is returned unchanged."""
    if type(value) is int:
        return value
    if type(value) is float and math.isfinite(value) and value == int(value):
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,6}", value.strip()):
        return int(value.strip())
    return value


def normalize_capabilities(data: Any) -> Any:
    """A copy of the capability list with numeric strings and whole floats as integers.

    The vendored parser accepts integers only; a gateway that sends ``"7"`` or ``7.0`` for a
    level or a minimum/maximum would otherwise drop the field (for example the fan speeds,
    which then made manual climate look unsupported). Only level, min/max, id and support-list
    fields are converted; nothing is added or removed.
    """
    if isinstance(data, list):
        return [normalize_capabilities(v) for v in data]
    if not isinstance(data, dict):
        return data
    out = {}
    for key, value in data.items():
        if isinstance(value, (dict, list)) and not (_LIST_KEY.search(key) and isinstance(value, list)):
            out[key] = normalize_capabilities(value)
        elif _LIST_KEY.search(key) and isinstance(value, list):
            out[key] = [_as_int(v) for v in value]
        elif _NUMERIC_KEY.search(key):
            out[key] = _as_int(value)
        else:
            out[key] = value
    return out


def remote_groups(data: Any) -> dict[str, list[dict]]:
    """The remoteCapability groups of a (normalized) capability list; {} if absent."""
    records = data.get("capabilities") if isinstance(data, dict) else None
    record = records[0] if isinstance(records, list) and records else data
    capability = record.get("capability", record) if isinstance(record, dict) else None
    remote = capability.get("remoteCapability") if isinstance(capability, dict) else None
    if not isinstance(remote, dict):
        return {}
    if "chargerCapabilities" in remote and "chargerCapability" not in remote:
        remote = dict(remote, chargerCapability=remote["chargerCapabilities"])
    return {k: [i for i in v if isinstance(i, dict)] for k, v in remote.items() if isinstance(v, list)}


def level(groups: dict, group: str, field: str, match: dict | None = None) -> int | None:
    """The field's level (0–3) in the group's switched-on entry; 0 if the group is off; None if unlisted."""
    if not groups:
        return None
    items = [i for i in groups.get(group, []) if all(i.get(k) == v for k, v in (match or {}).items())]
    if not items:
        return 0          # the list is there but does not offer this group (or this seat)
    on = [i for i in items if type(i.get("controlCapability")) is int and i["controlCapability"] >= 1]
    if not on:
        return 0
    values = [i.get(field) for i in on if field in i]
    if not values:
        return None
    return max(v if type(v) is int and 0 <= v <= 3 else 0 for v in values)


def _raw_list(groups: dict, group: str, field: str) -> list[int] | None:
    for item in groups.get(group, []):
        if isinstance(item.get(field), list):
            return [v for v in item[field] if type(v) is int]
    return None


# id, label, group, capability (group, field, match) or None, policy actions, profile equipment key, note
_SPEC: list[tuple] = [
    # vehicle
    ("lock", "Door lock", "vehicle", ("doorCapabilities", "lockCapability", None), ("lock", "unlock"), None, ""),
    ("windows", "Windows", "vehicle", ("windowCapabilities", "openModeCapability", None),
     ("windows_open", "windows_close"), None, ""),
    ("tailgate", "Tailgate", "vehicle", ("hatchCapabilities", "openModeCapability", {"hatch": 3}),
     ("tailgate_open", "tailgate_close"), "powered_tailgate", ""),
    ("sunroof", "Sunroof", "vehicle", ("sunroofCapabilities", "openModeCapability", None),
     ("sunroof_open", "sunroof_close"), "sunroof", ""),
    ("horn", "Horn", "vehicle", ("hornCapabilities", "hootCapability", None), ("horn_on", "horn_off"), None, ""),
    ("flash", "Flash lights", "vehicle", ("lightCapabilities", "openCapability", None),
     ("flash_on", "flash_off"), None, ""),
    ("hazard", "Hazard lights", "vehicle", None, (), None,
     "No hazard-light command exists in the GAC API this cockpit uses. The indicator state is read-only."),
    ("headlights", "Headlights", "vehicle", None, (), None,
     "Read from the status report when on. There is no remote headlight command; use Flash lights."),
    ("locator", "Vehicle locator", "vehicle", ("locatorCapabilities", "enableCapability", None), (), None,
     "The car lists a locator, but the API has no locator command. Use Horn or Flash lights, or the Location card."),
    ("location", "Location", "vehicle", ("positionCapabilities", "latitudeCapability", None), (), None,
     "Coordinates stay hidden until you reveal them."),
    # climate
    ("climate", "A/C on / off", "climate", ("airConditionCapabilities", "temperatureCapability", None),
     ("climate_on", "climate_off"), None, ""),
    ("temperature", "Target temperature", "climate", ("airConditionCapabilities", "temperatureCapability", None),
     ("climate_temperature",), None, ""),
    ("auto_mode", "Auto mode", "climate", ("airConditionCapabilities", "enableAutoModeCapability", None),
     ("climate_on",), None, ""),
    ("fan_speed", "Fan speed", "climate", ("airConditionCapabilities", "windStrengthCapability", None),
     ("climate_manual",), None, ""),
    ("airflow", "Airflow direction", "climate", ("airConditionCapabilities", "blowingModeCapability", None),
     ("climate_manual",), None, "Outlet codes are the car's own; 1–4 were accepted by an Aion UT."),
    ("circulation", "Air circulation", "climate", ("airConditionCapabilities", "cyclingModeCapability", None),
     ("climate_manual",), None, "1 recirculate, 2 fresh air (Aion UT). Applied while the A/C runs."),
    ("compressor", "Compressor (fan only when off)", "climate",
     ("airConditionCapabilities", "enableAirCompressorCapability", None), ("climate_manual",), None, ""),
    ("sterilisation", "Cabin sterilisation", "climate",
     ("airConditionCapabilities", "airConditionAntivirusModeCapability", None),
     ("sterilisation_on", "sterilisation_off"), "cabin_sterilisation", ""),
    ("air_purifier", "Air purifier", "climate", ("airConditionCapabilities", "enableAirCleanerCapability", None),
     (), "air_purifier", "Listed by the car, but the API has no air-purifier command."),
    ("front_defrost", "Front defrost", "climate",
     ("airConditionCapabilities", "enableFrontDefrosterCapability", None), (), None, ""),
    ("rear_defrost", "Rear defrost", "climate",
     ("airConditionCapabilities", "enableRearDefrosterCapability", None), (), None, ""),
    ("cabin_ventilation", "Cabin ventilation", "climate", ("windowCapabilities", "ventilateModeCapability", None),
     ("ventilate_on", "ventilate_off"), None, ""),
    # seats
    *[(f"seat_{i}_ventilation", f"{name} ventilation", "seats",
       ("seatTemperatureCapabilities", "enableWindCapability", {"seat": i}), (f"seat_{i}_ventilation",),
       eq, "") for i, name, eq in ((1, "Driver seat", "driver_seat_ventilation"),
                                   (2, "Passenger seat", "passenger_seat_ventilation"),
                                   (3, "Rear left seat", "rear_seat_ventilation"),
                                   (4, "Rear right seat", "rear_seat_ventilation"))],
    *[(f"seat_{i}_heating", f"{name} heating", "seats",
       ("seatTemperatureCapabilities", "temperatureCapability", {"seat": i}), (), "seat_heating",
       "The API has no seat-heating command.") for i, name in ((1, "Driver seat"), (2, "Passenger seat"))],
    ("massage", "Massage seats", "seats", None, (), "massage_seats", "No remote command."),
    # charging
    ("charging_status", "Charging status", "charging", ("chargingCapabilities", "chargingStatusCapability", None),
     (), None, ""),
    ("charge_current", "Charging current", "charging", ("chargingCapabilities", "chargingCurrentCapability", None),
     (), None, "Live reading."),
    ("charge_current_limit", "Charging-current limit", "charging", None, (), None,
     "Not available: the car lists charging current as read-only, and the API has no command that sets a limit."),
    ("charge_voltage", "Charging voltage", "charging", ("chargingCapabilities", "chargingVoltageCapability", None),
     (), None, ""),
    ("charge_schedule", "Charging mode and schedule", "charging",
     ("chargingCapabilities", "chargingModeCapability", None), ("charge_now", "charge_resume", "charge_schedule"), None,
     "Set the times under Charging. Charge now and Resume schedule are in Charging controls."),
    ("plug", "Plug connection", "charging", ("chargerCapability", "plugCapability", None), (), None, ""),
    ("charger_lock", "Charger lock", "charging", ("chargerCapability", "lockCapability", None),
     ("charger_unlock",), None, ""),
    # battery
    ("soc", "Battery SOC", "battery", ("drivingOverviewCapabilities", "remainElectricityPercentageCapability", None),
     (), None, ""),
    ("range", "Remaining range", "battery", ("drivingOverviewCapabilities", "remainVoyageCourseCapability", None),
     (), None, ""),
    ("battery_temp", "Battery temperature", "battery", ("batteryCapabilities", "temperatureCapability", None),
     (), None, ""),
    ("aux_voltage", "12 V battery voltage", "battery", ("batteryCapabilities", "voltageCapability", None),
     (), None, ""),
    ("precondition", "Battery preconditioning", "battery",
     ("batteryPretreatmentCapabilities", "batteryPretreatmentModeCapability", None),
     ("precondition_on", "precondition_off"), "battery_preconditioning",
     "Start (mode 1) and cancel (mode 0) are offered. Scheduled modes 2 and 3 are listed by the car but not sent."),
    # security
    ("anti_theft", "Anti-theft", "security", ("antiTheftCapabilities", "enableCapability", None), (), None, ""),
    # environment
    ("pm25", "PM2.5", "environment", ("environmentCapabilities", "pm25Capability", None), (), "pm25_sensor", ""),
    ("cabin_temp", "Cabin temperature", "environment",
     ("environmentCapabilities", "temperatureInsideCarCapability", None), (), None, ""),
    ("outside_temp", "Outside temperature", "environment",
     ("environmentCapabilities", "temperatureOutsideCarCapability", None), (), None, ""),
]
FEATURE_IDS = tuple(spec[0] for spec in _SPEC)

PRECONDITION_MODE_LABELS = {0: "Cancel", 1: "Start now", 2: "Once (scheduled)", 3: "Repeat (scheduled)"}


def _physical(profile: dict | None, key: str | None) -> dict[str, Any]:
    if not key:
        return {"state": "not_applicable", "source": None}
    if profile is None:
        return {"state": "unknown", "source": None}
    item = (profile.get("equipment") or {}).get(key)
    if not isinstance(item, dict):
        return {"state": "unknown", "source": None}
    fitted = item.get("fitted")
    return {"state": "fitted" if fitted is True else "not_fitted" if fitted is False else "unverified",
            "source": item.get("source"), "note": item.get("note")}


def build(raw_caps: Any, actions: dict[str, dict], profile: dict | None) -> dict[str, Any]:
    """The registry for one vehicle.

    ``raw_caps`` is the car's capability list (or None), ``actions`` the command policy's
    availability per action name, ``profile`` the chosen vehicle profile (or None).
    """
    groups = remote_groups(normalize_capabilities(raw_caps)) if raw_caps else {}
    features = {}
    for fid, label, group, cap, action_names, eq_key, note in _SPEC:
        lvl = level(groups, *cap) if cap else None
        readable = None if lvl is None else lvl in (1, 3)
        listed_control = None if lvl is None else lvl in (2, 3)
        offered = [a for a in action_names if a in actions]
        available = [a for a in offered if actions[a]["state"] == "available"]
        physical = _physical(profile, eq_key)
        if available:
            state = "control_available"
        elif readable:
            state = "read_only"
        elif lvl == 0 or physical["state"] == "not_fitted":
            state = "unsupported"
        elif physical["state"] == "fitted":
            state = "supported"
        elif physical["state"] == "unverified":
            state = "specification_unverified"
        else:
            state = "unknown"
        if fid in ("hazard", "charge_current_limit", "headlights") and state in ("unknown", "supported"):
            state = "unsupported" if fid != "headlights" else "read_only"
        sources = []
        if lvl is not None:
            sources.append("vehicle_capability")
        if physical["source"]:
            sources.append(physical["source"])
        if offered:
            sources.append("api_operation_catalog")
        features[fid] = {
            "label": label, "group": group, "state": state, "sources": sources,
            "physical": physical,
            "read": {"state": "yes" if readable else "no" if readable is False else "unknown",
                     "level": lvl, "source": "vehicle_capability" if lvl is not None else None},
            "control": {"state": "available" if available else
                        ("listed_by_car" if listed_control and offered else
                         "no_command" if listed_control and not offered else
                         "not_listed" if listed_control is False else "unknown"),
                        "actions": {a: actions[a] for a in offered}},
            "note": note,
        }
    # Ranges as the car lists them, untruncated, next to what this cockpit sends.
    raw_modes = _raw_list(groups, "batteryPretreatmentCapabilities", "supportBatteryPretreatmentModes")
    features["precondition"]["modes"] = [
        {"code": m, "label": PRECONDITION_MODE_LABELS.get(m, f"Mode {m}"), "sendable": m in (0, 1)}
        for m in (raw_modes or [])]
    features["charge_schedule"]["modes"] = _raw_list(groups, "chargingCapabilities", "supportChargingModes") or []
    features["airflow"]["codes"] = _raw_list(groups, "airConditionCapabilities", "supportBlowingModes") or []
    features["circulation"]["codes"] = _raw_list(groups, "airConditionCapabilities", "supportCyclingModes") or []
    return {"features": features, "capability_list": bool(groups),
            "levels": {"0": "none", "1": "read", "2": "control", "3": "read and control"}}
