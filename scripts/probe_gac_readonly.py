#!/usr/bin/env python3
"""Read-only AION PH Cockpit probe. Uses an existing browser session; never logs in or sends commands."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import requests

SENSITIVE = re.compile(
    r"(vin|phone|mobile|token|cookie|secret|password|authorization|"
    r"latitude|longitude|gps|coordinate|address)",
    re.I,
)


def redact(value: Any, key: str = "") -> Any:
    if SENSITIVE.search(key):
        if "vin" in key.lower() and isinstance(value, str):
            return "REDACTED"
        return "REDACTED"
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def main() -> int:
    p = argparse.ArgumentParser(description="Read-only GAC telemetry/capability probe for AION PH Cockpit")
    p.add_argument("--base-url", default=os.getenv("AION_BASE_URL", "http://127.0.0.1:8000"),
                   help="Cockpit URL (default: http://127.0.0.1:8000)")
    p.add_argument("--output", default="gac_probe_export.json", help="Output JSON file")
    p.add_argument("--include-diagnostics", action="store_true", help="Include sanitized connection diagnostics")
    p.add_argument("--delay", type=float, default=2.0, help="Seconds between read requests (default: 2)")
    args = p.parse_args()

    sid = os.getenv("AION_SID")
    csrf = os.getenv("AION_CSRF")
    if not sid or not csrf:
        print(
            "Missing AION_SID or AION_CSRF. Use active cockpit browser "
            "session values; never paste them into chat.",
            file=sys.stderr,
        )
        return 2

    base = args.base_url.rstrip("/") + "/"
    session = requests.Session()
    session.cookies.set("aion_sid", sid)
    headers = {"X-CSRF-Token": csrf, "Accept": "application/json"}
    paths = [("session", "api/session"), ("vehicles", "api/vehicles"),
             ("capabilities", "api/vehicle/capabilities"), ("status", "api/vehicle/status?refresh=true")]
    if args.include_diagnostics:
        paths.append(("diagnostics", "api/diagnostics"))

    report: dict[str, Any] = {
        "probe": {"tool": "aion-ph-cockpit-readonly-cli", "created_at": datetime.now(UTC).isoformat(),
                  "base_url": args.base_url,
            "mode": "READ_ONLY",
            "note": "No login, commands, or vehicle controls are invoked.",
        },
        "results": {}
    }
    for name, path in paths:
        try:
            response = session.get(urljoin(base, path), headers=headers, timeout=30)
            try:
                body: Any = response.json()
            except ValueError:
                body = {"non_json_response": response.text[:1000]}
            report["results"][name] = {"http_status": response.status_code, "data": redact(body)}
            if response.status_code >= 400:
                print(f"[{name}] HTTP {response.status_code}", file=sys.stderr)
            else:
                print(f"[{name}] OK")
        except requests.RequestException as exc:
            report["results"][name] = {"error": type(exc).__name__, "message": str(exc)[:300]}
            print(f"[{name}] ERROR: {type(exc).__name__}", file=sys.stderr)
        time.sleep(max(0.5, args.delay))

    out = Path(args.output)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nSaved sanitized probe report: {out.resolve()}")
    print("Review the JSON before sharing. Session values are never written to the report.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
