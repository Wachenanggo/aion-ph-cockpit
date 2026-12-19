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
from typing import Any

from .._vendor.gac_connect import commands as lib_commands
from .._vendor.gac_connect.capabilities import Capabilities, Support


@dataclass(frozen=True)
class Action:
    name: str
    command: str          # library catalog name
    feature: str          # capability feature
    confirm: bool
    label: str
    warning: str


ACTIONS: dict[str, Action] = {a.name: a for a in (
    Action("climate_on", "aircon-on", "climate", True, "Start climate (Auto)",
           "The air-conditioning will run in the parked car for the chosen time and use battery."),
    Action("climate_off", "aircon-off", "climate", False, "Stop climate", ""),
    Action("climate_temperature", "aircon-temperature", "climate", False, "Set temperature",
           "Adjusts the target temperature of A/C that is already running."),
    Action("climate_fan", "aircon-manual-on", "climate", True, "Start climate with fan speed",
           "The air-conditioning will run manually at the chosen fan speed and use battery."),
    Action("lock", "lock", "doors", False, "Lock doors", ""),
    Action("unlock", "unlock", "doors", True, "Unlock doors",
           "The doors will unlock remotely. Anyone near the car could open it."),
    Action("windows_close", "window-close", "windows", False, "Close windows", ""),
    Action("windows_open", "window-open", "windows", True, "Open windows",
           "The windows will open remotely. Rain or theft risk."),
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
               "climate_fan": {"temperature", "minutes", "fan_speed"}}.get(action.name, set())
    extra = set(params) - allowed
    if extra:
        raise ValueError(f"unexpected parameter(s): {', '.join(sorted(extra))}")
    out: dict[str, Any] = {}
    if action.name in {"climate_on", "climate_temperature", "climate_fan"}:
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
    return out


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
    if action.name == "lock":
        return await client.lock(vin)
    if action.name == "unlock":
        return await client.unlock(vin)
    if action.name == "windows_close":
        return await client.command(vin, "window-close")
    if action.name == "windows_open":
        return await client.command(vin, "window-open")
    raise ValueError("unknown action")
