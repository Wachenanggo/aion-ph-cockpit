"""Read-only probe of what GAC actually returns, for the API terminal.

The dashboard shows only the fields this app has decoded. The probe shows the rest: the
car's whole status report and its capability list, so the owner can see which data their
car really sends (trip, tyre or charge fields under names nobody has mapped yet).

Everything leaves the server through ``sanitize``: identifiers, credentials and position
are replaced before the browser sees them. Nothing here can send to the car.
"""
from __future__ import annotations

import re
from typing import Any

from .._vendor.gac_connect.alerts import parse_alerts

REDACTED = "[redacted]"

# Keys whose values identify the owner, the car, the session or where the car is.
_SENSITIVE_KEY = re.compile(
    r"(vin|plate|phone|mobile|^tel|email|token|cookie|secret|password|passwd|auth|^sign$|signature|"
    r"latitude|longitude|^lat$|^lng$|^lon$|gps|coordinate|address|street|city|district|province|"
    r"userid|user_id|uid|accountid|imei|iccid|imsi|msisdn|sim|deviceid|tinyid|name)",
    re.IGNORECASE,
)
_VIN = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
_PHONE = re.compile(r"(?<![0-9])\+?63[0-9 ]{9,13}|(?<![0-9])09[0-9]{9}(?![0-9])")
_TOKENISH = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")

MAX_DEPTH = 12
MAX_ITEMS = 200


def sanitize(value: Any, key: str = "", depth: int = 0) -> Any:
    """A copy of ``value`` with sensitive keys and identifier-like strings replaced."""
    if key and _SENSITIVE_KEY.search(key):
        return REDACTED
    if depth > MAX_DEPTH:
        return "[too deep]"
    if isinstance(value, dict):
        return {str(k)[:80]: sanitize(v, str(k), depth + 1) for k, v in list(value.items())[:MAX_ITEMS]}
    if isinstance(value, (list, tuple)):
        return [sanitize(v, "", depth + 1) for v in list(value)[:MAX_ITEMS]]
    if isinstance(value, str):
        text = _VIN.sub("<VIN>", value[:500])
        text = _PHONE.sub("<PHONE>", text)
        return _TOKENISH.sub("<TOKEN>", text)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(type(value).__name__)


def report_outline(report: dict) -> list[dict[str, Any]]:
    """Each accessor in the report, how many items it has and which fields they carry."""
    out = []
    for name in sorted(report):
        value = report[name]
        items = value if isinstance(value, list) else [value]
        fields = sorted({k for item in items if isinstance(item, dict) for k in item})
        out.append({"accessor": name, "items": len(items) if isinstance(value, list) else 1, "fields": fields})
    return out


def alerts_payload(page: Any, limit: int = 20) -> list[dict[str, Any]]:
    """The car's alert list as plain values. Raises ResponseError for a reply that is not a list."""
    alerts = parse_alerts(page)[:limit]
    return [{
        "time": a.created.isoformat() if a.created else None,
        "type": a.key,
        "title": a.title,
        "message": sanitize(a.message) if a.message else None,
        "code": f"{a.source}/{a.object}/{a.reason}",
    } for a in alerts]
