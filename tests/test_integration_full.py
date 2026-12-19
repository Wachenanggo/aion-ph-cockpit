"""Full stack: the real app, the real vendored GacClient, a protocol-level fake GAC.

This proves the pieces fit for a PH account against mocked upstream responses.
It does NOT prove compatibility with GAC's real servers; see docs/TESTING.md.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app._vendor.gac_connect import limits
from app.main import create_app
from tests.conftest import TEST_VIN, FakeGacServer, make_settings


@pytest.fixture
def stack(monkeypatch, tmp_path, gac_server: FakeGacServer):
    from app._vendor.gac_connect import client as lib_client

    # A fresh shared limiter with its own state file, without the 1 s spacing.
    fresh = limits.Limiter(min_gap=0, state_path=tmp_path / "limits.json")
    monkeypatch.setattr(lib_client, "DEFAULT_LIMITER", fresh)
    app = create_app(make_settings(), http_session=gac_server)
    with TestClient(app, base_url="https://testserver") as c:
        csrf = c.get("/api/session").json()["csrf"]
        yield c, {"x-csrf-token": csrf}, gac_server


def test_ph_sign_in_to_dashboard(stack):
    c, h, server = stack
    r = c.post("/api/auth/start", json={"region": "PH", "mobile": "+63 917 123 4567",
                                        "acknowledge_session_conflict": True}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["captcha"]["background"] == "QkFDSw=="
    assert r.json()["phone_display"].startswith("+63")
    r = c.post("/api/auth/puzzle", json={"x": 3}, headers=h)          # wrong slide
    assert r.json()["retry"] is True
    r = c.post("/api/auth/puzzle", json={"x": 120}, headers=h)
    assert r.json()["step"] == "code", r.text
    r = c.post("/api/auth/verify", json={"code": "246810"}, headers=h)
    assert r.status_code == 200, r.text
    vehicles = r.json()["vehicles"]
    assert len(vehicles) == 1 and vehicles[0]["selected"]

    st = c.get("/api/vehicle/status?refresh=true").json()
    assert st["source"] == "live" and st["battery"]["soc_percent"] == 72.0
    assert st["battery"]["range_km"] == 296 and st["charging"]["state"] == "charging"

    caps = c.get("/api/vehicle/capabilities").json()
    assert caps["actions"]["lock"]["state"] == "available"

    paths = [req["path"].rsplit("/", 1)[-1] for req in server.requests]
    # No vehicle command was sent by sign-in, discovery or status reads.
    assert not [req for req in server.requests if "/access_gateway/" in req["path"]
                and not req["path"].endswith(("get_vehicle_status", "get_capability"))]
    assert "get_vehicle_status" in paths and "get_capability" in paths
    sms = next(req for req in server.requests if req["path"].endswith("send-verify-code/sec"))
    assert sms["body"]["countryTelCode"] == "+63" and sms["body"]["mobile"] == "9171234567"

    r = c.post("/api/vehicle/commands", json={"action": "lock"}, headers=h)
    assert r.status_code == 200, r.text
    cmd = server.requests[-1]
    assert cmd["path"].endswith("/door/lock") and cmd["body"] == {"vin": TEST_VIN}
    res = c.get(f"/api/vehicle/commands/{r.json()['command_id']}").json()
    assert res["state"] == "succeeded"
