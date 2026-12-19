"""Security properties: auth, CSRF, isolation, cookies, headers, redaction, rate limits."""
from __future__ import annotations

import logging

import pytest
from cryptography.fernet import Fernet

from app.config import ConfigError, load_settings
from app.logging_setup import JsonFormatter, redact
from app.security.rate_limit import RateLimited, RateLimiter, Rule
from tests.conftest import TEST_VIN, Browser, FakeClient

PROTECTED_GETS = ["/api/vehicles", "/api/vehicle/status", "/api/vehicle/capabilities", "/api/vehicle/commands/x"]


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_unauthenticated_reads_refused(browser, path):
    r = browser.get(path)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "not_signed_in"


def test_unauthenticated_command_refused(browser):
    r = browser.post("/api/vehicle/commands", {"action": "lock"})
    assert r.status_code == 401
    assert not FakeClient.instances


@pytest.mark.parametrize("path,body", [
    ("/api/auth/start", {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True}),
    ("/api/vehicle/commands", {"action": "lock"}),
    ("/api/auth/logout", {}),
    ("/api/reconnect", {}),
])
def test_csrf_required_on_state_changes(browser, path, body):
    r = browser.post(path, body, csrf=False)
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = browser.post(path, body, csrf=False, headers={"x-csrf-token": "wrong"})
    assert r.status_code == 403


def test_cross_origin_refused_even_with_token(browser):
    r = browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567",
                                         "acknowledge_session_conflict": True},
                     headers={"origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "bad_origin"
    ok = browser.post("/api/auth/start", {"region": "PH", "mobile": "09171234567",
                                          "acknowledge_session_conflict": True},
                      headers={"origin": "https://testserver"})
    assert ok.status_code == 200


def test_csrf_token_is_per_session(app_factory):
    a, b = Browser(app_factory()), None
    try:
        b = Browser(a.c.app)
        assert a.csrf != b.csrf
        r = b.c.post("/api/auth/logout", json={}, headers={"x-csrf-token": a.csrf})
        assert r.status_code == 403
    finally:
        a.close()
        if b:
            b.close()


def test_session_isolation_between_users(app_factory):
    app = app_factory()
    alice, mallory = Browser(app), Browser(app)
    try:
        alice.sign_in()
        alice_vehicle = alice.get("/api/vehicles").json()["vehicles"][0]["id"]
        # Mallory is not signed in: none of Alice's data is reachable.
        assert mallory.get("/api/vehicle/status").status_code == 401
        assert mallory.post("/api/vehicles/select", {"vehicle_id": alice_vehicle}).status_code == 401
        # Mallory signs in to a different account with a different car.
        mallory.post("/api/auth/start", {"region": "PH", "mobile": "09998887777",
                                         "acknowledge_session_conflict": True})
        FakeClient.instances[-1].vehicles[0].vin = "LMGOTHER00000002X"[:17]
        mallory.post("/api/auth/puzzle", {"x": 120})
        mallory.post("/api/auth/verify", {"code": "246810"})
        r = mallory.post("/api/vehicles/select", {"vehicle_id": alice_vehicle})
        assert r.status_code == 404                      # same reply as a non-existent id
        st = mallory.get("/api/vehicle/status?refresh=true").json()
        assert TEST_VIN not in str(st)
        assert alice.c.cookies.get("aion_sid") != mallory.c.cookies.get("aion_sid")
        # Each session drives only its own client.
        assert FakeClient.instances[0] is not FakeClient.instances[-1]
    finally:
        alice.close()
        mallory.close()


def test_forged_session_cookie_ignored(app_factory):
    b = Browser(app_factory())
    try:
        b.sign_in()
        b.c.cookies.clear()
        b.c.cookies.set("aion_sid", "forged-session-id")
        r = b.c.get("/api/vehicle/status")
        assert r.status_code == 401
    finally:
        b.close()


def test_cookie_flags(app_factory):
    from fastapi.testclient import TestClient

    with TestClient(app_factory(), base_url="https://testserver") as c:
        raw = c.get("/api/session").headers["set-cookie"]
    assert raw.startswith("aion_sid=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age="):
        assert flag in raw


def test_security_headers(browser):
    r = browser.get("/")
    h = r.headers
    assert "default-src 'self'" in h["content-security-policy"]
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-frame-options"] == "DENY"
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "no-referrer"
    assert "max-age" in h["strict-transport-security"]


def test_api_docs_disabled(browser):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert browser.get(path).status_code == 404


def test_validation_errors_do_not_echo_input(browser):
    secret = "123456-secret-like-value"
    r = browser.post("/api/auth/verify", {"code": secret})
    assert r.status_code == 422 and secret not in r.text


def test_auth_start_rate_limited_per_phone(browser):
    body = {"region": "PH", "mobile": "09171234567", "acknowledge_session_conflict": True}
    codes = [browser.post("/api/auth/start", body).status_code for _ in range(6)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


def test_auth_start_rate_limited_per_ip(browser):
    codes = []
    for i in range(11):
        body = {"region": "PH", "mobile": f"0917000{i:04d}", "acknowledge_session_conflict": True}
        codes.append(browser.post("/api/auth/start", body).status_code)
    assert codes[-1] == 429 and codes[:10] == [200] * 10


def test_phone_allowlist(app_factory):
    b = Browser(app_factory(allowed_phones=frozenset({"+639171234567"})))
    try:
        r = b.post("/api/auth/start", {"region": "PH", "mobile": "09998887777", "acknowledge_session_conflict": True})
        assert r.status_code == 403 and r.json()["error"]["code"] == "phone_not_allowed"
        assert not FakeClient.instances    # nothing was sent to GAC
        r = b.post("/api/auth/start", {"region": "PH", "mobile": "+63 917 123 4567",
                                       "acknowledge_session_conflict": True})
        assert r.status_code == 200
    finally:
        b.close()


def test_rate_limiter_window():
    now = [0.0]
    rl = RateLimiter({"x": Rule(2, 10)}, clock=lambda: now[0])
    rl.hit("x", "a")
    rl.hit("x", "a")
    with pytest.raises(RateLimited) as exc:
        rl.hit("x", "a")
    assert exc.value.retry_after == 10
    rl.hit("x", "b")          # other keys unaffected
    now[0] = 10.5
    rl.hit("x", "a")          # window slid


@pytest.mark.parametrize("text,leak", [
    ("mobile +639171234567 failed", "+639171234567"),
    ("number 09171234567", "09171234567"),
    (f"vin {TEST_VIN}", TEST_VIN),
    ("token=abc.def.ghi-secret", "abc.def.ghi-secret"),
    ('{"refreshToken": "rt-123"}', "rt-123"),
    ("verify_code=246810", "246810"),
    ("Authorization: eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlc2lnbmF0dXJl", "eyJhbGci"),
])
def test_redaction(text, leak):
    assert leak not in redact(text)


def test_log_formatter_redacts_and_drops_tracebacks():
    rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "login for %s", ("+639171234567",), None)
    try:
        raise ValueError("token=supersecret")
    except ValueError:
        import sys
        rec.exc_info = sys.exc_info()
    out = JsonFormatter().format(rec)
    assert "+639171234567" not in out and "supersecret" not in out and "ValueError" in out


def test_production_requires_session_secret(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with pytest.raises(ConfigError):
        load_settings()
    monkeypatch.setenv("SESSION_SECRET", "short")
    with pytest.raises(ConfigError):
        load_settings()
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    assert load_settings().production


@pytest.mark.parametrize("name,value", [
    ("ENCRYPTION_KEY", "not-a-fernet-key"), ("GAC_REGION", "XX"), ("ALLOWED_PHONES", "0917"),
    ("COOKIE_SECURE", "maybe"), ("SESSION_IDLE_MINUTES", "1"), ("LOG_LEVEL", "LOUD"),
    ("GAC_ALLOWED_REGIONS", "TH"),
])
def test_invalid_config_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        load_settings()


def test_valid_config(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ALLOWED_PHONES", "+639171234567, +63 999 888 7777")
    s = load_settings()
    assert s.persistence_enabled and s.region == "PH"
    assert s.allowed_phones == {"+639171234567", "+639998887777"}
