"""Which remote actions this app offers, and when each may be sent.

An action is offered only when the vehicle's own capability list (or a
correlated successful result) shows the feature can be controlled remotely.
A reading such as "A/C is off" proves nothing about remote control. Actions
with a physical consequence require ``confirmed: true`` from an explicit user
confirmation dialog; the server refuses them otherwise.

Nothing in this module sends anything; it validates and describes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .._vendor.gac_connect import commands as lib_commands
from .._vendor.gac_connect import vehicle as lib_vehicle
from .._vendor.gac_connect.capabilities import Capabilities, Support


@dataclass(frozen=True)
class Action:
    name: str
    command: str          # library catalog name
    feature: str          # capability feature
    confirm: bool
    label: str
    warning: str


_SEAT_NAMES = {1: "driver seat", 2: "front passenger seat", 3: "rear left seat", 4: "rear right seat"}

ACTIONS: dict[str, Action] = {a.name: a for a in (
    Action("climate_on", "aircon-on", "climate", True, "Start climate (Auto)",
           "The air-conditioning will run in the parked car for the chosen time and use battery."),
    Action("climate_off", "aircon-off", "climate", False, "Stop climate", ""),
    Action("climate_temperature", "aircon-temperature", "climate", False, "Set temperature",
           "Adjusts the target temperature of A/C that is already running."),
    Action("climate_fan", "aircon-manual-on", "climate", True, "Start climate with fan speed",
           "The air-conditioning will run manually at the chosen fan speed and use battery."),
    # Manual start with any of fan speed, airflow outlet, air source and compressor (fan only).
    Action("climate_manual", "aircon-manual-on", "climate", True, "Start climate (manual)",
           "The air-conditioning will run manually with these settings and use battery."),
    Action("lock", "lock", "doors", False, "Lock doors", ""),
    Action("unlock", "unlock", "doors", True, "Unlock doors",
           "The doors will unlock remotely. Anyone near the car could open it."),
    Action("windows_close", "window-close", "windows", False, "Close windows", ""),
    Action("windows_open", "window-open", "windows", True, "Open windows",
           "The windows will open remotely. Rain or theft risk."),
    Action("tailgate_open", "tailgate-open", "tailgate", True, "Open tailgate",
           "The tailgate will open remotely. Make sure nothing and no one is behind the car."),
    Action("tailgate_close", "tailgate-close", "tailgate", True, "Close tailgate",
           "The tailgate will close remotely. Make sure nothing and no one is in its way."),
    Action("sunroof_open", "sunroof-open", "sunroof", True, "Open sunroof", "Rain or theft risk."),
    Action("sunroof_close", "sunroof-close", "sunroof", False, "Close sunroof", ""),
    Action("horn_on", "horn-on", "horn", True, "Sound horn",
           "The horn will sound at the car now. Use it to find your car, not to signal people."),
    Action("horn_off", "horn-off", "horn", False, "Stop horn", ""),
    Action("flash_on", "flash-on", "lights", True, "Flash lights",
           "The car's lights will flash now. The car must be parked with its hazard lights off."),
    Action("flash_off", "flash-off", "lights", False, "Stop flashing", ""),
    Action("sterilisation_on", "antivirus-on", "sterilisation", True, "Start cabin sterilisation",
           "Hot-air sterilisation runs for about 30 minutes in the parked, locked car with the windows closed. "
           "Nobody may be inside."),
    Action("sterilisation_off", "antivirus-off", "sterilisation", False, "Stop cabin sterilisation", ""),
    Action("ventilate_on", "ventilate-on", "ventilation", True, "Start cabin ventilation",
           "The car ventilates the cabin in the parked car; the windows may open slightly."),
    Action("ventilate_off", "ventilate-off", "ventilation", False, "Stop cabin ventilation", ""),
    *(Action(f"seat_{i}_ventilation", f"seat-{i}-ventilation-on", f"seat_{i}_ventilation", True,
             f"Set {_SEAT_NAMES[i]} ventilation",
             "Seat ventilation runs for up to 30 minutes and uses battery. The car must be locked and switched off.")
      for i in range(1, 5)),
    Action("precondition_on", "battery-precondition", "battery_precondition", True, "Start battery preconditioning",
           "The car heats or cools the battery now and uses energy. It must be locked and switched off."),
    Action("precondition_off", "battery-precondition-off", "battery_precondition", False,
           "Cancel battery preconditioning", ""),
    Action("charger_unlock", "charger-unlock", "charger_unlock", True, "Unlock charging connector",
           "The connector unlocks now: charging may stop and anyone could unplug the cable."),
    Action("charge_now", "charge-now", "charge_control", True, "Charge now",
           "The car charges whenever it is plugged in, ignoring its saved window until you resume the schedule."),
    Action("charge_resume", "charge-resume", "charge_control", True, "Resume charging schedule",
           "The car returns to the charging window it last reported."),
    Action("charge_schedule", "charge-schedule", "charge_control", True, "Save charging schedule",
           "This replaces the schedule saved in the car. Outside the chosen time the car does not charge from an "
           "AC charger, even when plugged in, until you press Charge now."),
)}

TRUSTED_SOURCES = {"vehicle_equipment", "confirmed_command"}


def availability(action: Action, caps: Capabilities | None, ranges: dict[str, tuple[int, ...]]) -> dict[str, str]:
    if caps is None:
        return {"state": "unknown", "reason": "The vehicle capability list has not been read."}
    cmd = caps.command(action.command)
    if cmd.state is Support.UNSUPPORTED:
        return {"state": "unsupported", "reason": "The vehicle reports that this is not supported."}
    feat = caps.feature(action.feature)
    if feat.state is Support.UNSUPPORTED:
        return {"state": "unsupported", "reason": "The vehicle reports that this is not supported."}
    if not (feat.state is Support.SUPPORTED and feat.source in TRUSTED_SOURCES) and cmd.state is not Support.SUPPORTED:
        return {"state": "unknown", "reason": "The vehicle capability list does not confirm remote control."}
    if action.name == "climate_fan" and not ranges.get("fan_speeds"):
        return {"state": "unsupported", "reason": "The vehicle lists no remote fan speeds."}
    if action.name == "climate_manual" and not any(
            ranges.get(k) for k in ("fan_speeds", "blowing_modes", "cycling_modes")):
        return {"state": "unsupported", "reason": "The vehicle lists no remote fan, airflow or air-source choices."}
    if action.name.startswith("seat_") and not ranges.get(f"{action.feature}_levels"):
        return {"state": "unsupported", "reason": "The vehicle lists no remote levels for this seat."}
    if action.name in ("precondition_on", "precondition_off"):
        mode = 1 if action.name == "precondition_on" else 0
        if mode not in (ranges.get("battery_precondition_modes") or ()):
            return {"state": "unsupported", "reason": "The vehicle does not list this preconditioning mode."}
    verified = cmd.state is Support.SUPPORTED
    return {"state": "available",
            "reason": "Confirmed by a successful result." if verified
            else "Listed as remotely controllable by the vehicle; not yet confirmed by a result."}


def _span(ranges: dict, key: str, default: tuple[float, float]) -> tuple[float, float]:
    value = ranges.get(key)
    if value and len(value) == 2:
        return max(default[0], value[0]), min(default[1], value[1])
    return default


def validate_params(action: Action, params: Any, ranges: dict[str, tuple[int, ...]]) -> dict[str, Any]:
    """Return keyword arguments for the GacClient method, or raise ValueError."""
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    allowed = {"climate_on": {"temperature", "minutes"}, "climate_temperature": {"temperature"},
               "climate_fan": {"temperature", "minutes", "fan_speed"},
               "climate_manual": {"temperature", "minutes", "fan_speed", "blowing_mode", "cycling_mode",
                                  "compressor"},
               "charge_schedule": {"start", "stop", "weekly", "until_soc"}}.get(action.name, set())
    if action.name.startswith("seat_"):
        allowed = {"level"}
    extra = set(params) - allowed
    if extra:
        raise ValueError(f"unexpected parameter(s): {', '.join(sorted(extra))}")
    out: dict[str, Any] = {}
    if action.name in {"climate_on", "climate_temperature", "climate_fan", "climate_manual"}:
        temperature = params.get("temperature", 24)
        minutes = params.get("minutes", 15)
        if isinstance(temperature, bool) or isinstance(minutes, bool):
            raise ValueError("temperature and minutes must be numbers")
        t, m = lib_commands.validate_climate(temperature, minutes)
        lo, hi = _span(ranges, "ac_temperature_range", lib_commands.CLIMATE_TEMP_RANGE)
        if not lo <= t <= hi:
            raise ValueError(f"temperature must be between {lo:g} and {hi:g} °C for this vehicle")
        mlo, mhi = _span(ranges, "ac_minutes_range", lib_commands.CLIMATE_MINUTES_RANGE)
        if action.name != "climate_temperature" and not mlo <= m <= mhi:
            raise ValueError(f"minutes must be between {mlo:g} and {mhi:g} for this vehicle")
        out["temperature"] = t
        if action.name != "climate_temperature":
            out["minutes"] = m
    if action.name == "climate_fan":
        speed = params.get("fan_speed")
        speeds = ranges.get("fan_speeds") or ()
        if type(speed) is not int or speed not in speeds:
            raise ValueError(f"fan_speed must be one of {', '.join(map(str, speeds)) or 'none'}")
        out["fan_speed"] = lib_commands.validate_fan_speed(speed)
    if action.name == "climate_manual":
        for key, rkey in (("fan_speed", "fan_speeds"), ("blowing_mode", "blowing_modes"),
                          ("cycling_mode", "cycling_modes")):
            value = params.get(key)
            if value is None:
                continue                     # omitted: the car keeps its current setting
            choices = ranges.get(rkey) or ()
            if type(value) is not int or value not in choices:
                raise ValueError(f"{key} must be one of {', '.join(map(str, choices)) or 'none'}")
            out[key] = value
        compressor = params.get("compressor", True)
        if type(compressor) is not bool:
            raise ValueError("compressor must be true or false")
        out["compressor"] = compressor
    if action.name == "charge_schedule":
        until_soc = params.get("until_soc", False)
        if type(until_soc) is not bool:
            raise ValueError("until_soc must be true or false")
        weekly = params.get("weekly", 0)
        if type(weekly) is not int:
            raise ValueError("weekly must be an integer from 0 to 127")
        if until_soc and params.get("stop") is not None:
            raise ValueError("a stop time cannot be combined with charging to the car's limit")
        out["start"] = lib_vehicle.validate_clock(params.get("start"))
        out["stop"] = None if until_soc else lib_vehicle.validate_clock(params.get("stop"))
        if out["start"] == out["stop"]:
            raise ValueError("start and stop must differ")
        out["weekly"] = lib_vehicle.validate_weekly(weekly)
        out["until_soc"] = until_soc
    if action.name.startswith("seat_"):
        lvl = params.get("level")
        levels = (0, *(ranges.get(f"{action.feature}_levels") or ()))
        if type(lvl) is not int or lvl not in levels:
            raise ValueError(f"level must be one of {', '.join(map(str, levels))}")
        out["seat"] = int(action.feature.split("_")[1])
        out["level"] = lib_commands.validate_seat_level(lvl)
    return out


# Actions sent as the library catalog command with no parameters.
_CATALOG_ONLY = frozenset({"tailgate_open", "tailgate_close", "sunroof_open", "sunroof_close", "horn_on", "horn_off",
                           "flash_on", "flash_off", "sterilisation_on", "sterilisation_off", "ventilate_on",
                           "ventilate_off", "precondition_on", "precondition_off", "charger_unlock"})


def check_window(kwargs: dict[str, Any], tz: ZoneInfo, now: datetime | None = None) -> None:
    """Raise ValueError when the library could not build this window now (a one-time window about to end)."""
    lib_vehicle.window_operation(kwargs["start"], kwargs["stop"], tz, weekly=kwargs["weekly"],
                                 until_soc=kwargs["until_soc"], now=now)


async def dispatch(client: Any, action: Action, vin: str, kwargs: dict[str, Any]) -> Any:
    """Call the library method for an already validated and confirmed action. Never retried."""
    if action.name == "climate_on":
        return await client.climate_on(vin, temperature=kwargs["temperature"], minutes=kwargs["minutes"])
    if action.name == "climate_off":
        return await client.climate_off(vin)
    if action.name == "climate_temperature":
        return await client.climate_set_temperature(vin, kwargs["temperature"])
    if action.name == "climate_fan":
        return await client.climate_manual_on(vin, temperature=kwargs["temperature"], minutes=kwargs["minutes"],
                                              fan_speed=kwargs["fan_speed"])
    if action.name == "climate_manual":
        return await client.climate_manual_on(
            vin, temperature=kwargs["temperature"], minutes=kwargs["minutes"], fan_speed=kwargs.get("fan_speed"),
            blowing_mode=kwargs.get("blowing_mode"), cycling_mode=kwargs.get("cycling_mode"),
            compressor=kwargs["compressor"])
    if action.name.startswith("seat_"):
        return await client.set_seat_ventilation_level(vin, kwargs["seat"], kwargs["level"])
    if action.name == "charge_now":
        return await client.charge_now(vin)
    if action.name == "charge_resume":
        return await client.resume_schedule(vin)
    if action.name == "charge_schedule":
        return await client.set_charge_window(vin, kwargs["start"], kwargs["stop"], weekly=kwargs["weekly"],
                                              until_soc=kwargs["until_soc"])
    if action.name in _CATALOG_ONLY:
        return await client.command(vin, ACTIONS[action.name].command)
    if action.name == "lock":
        return await client.lock(vin)
    if action.name == "unlock":
        return await client.unlock(vin)
    if action.name == "windows_close":
        return await client.command(vin, "window-close")
    if action.name == "windows_open":
        return await client.command(vin, "window-open")
    raise ValueError("unknown action")
