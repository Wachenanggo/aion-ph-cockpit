"""Session expiry and the encrypted restart-surviving vault cookie."""
from __future__ import annotations

import time

from cryptography.fernet import Fernet

from app.security.sessions import SessionManager, Vault
from tests.conftest import TEST_VIN, Browser, FakeClient


def test_idle_expiry():
    m = SessionManager(idle_seconds=60, absolute_seconds=3600, max_sessions=10)
    s = m.create()
    assert m.get(s.id) is s
    s.last_seen -= 61
    assert m.get(s.id) is None


def test_absolute_expiry_after_sign_in():
    m = SessionManager(idle_seconds=600, absolute_seconds=3600, max_sessions=10)
    s = m.create()
    s.signed_in_at = time.time() - 3601
    assert m.get(s.id) is None


def test_session_cap_evicts_anonymous_first():
    m = SessionManager(idle_seconds=600, absolute_seconds=3600, max_sessions=2)
    a = m.create()
    a.signed_in_at, a.client = time.time(), object()
    m.create()
    m.create()
    assert m.get(a.id) is a and len(m) == 2


def test_get_rejects_oversized_ids():
    m = SessionManager(idle_seconds=600, absolute_seconds=3600, max_sessions=2)
    assert m.get("x" * 500) is None


def test_vault_roundtrip_and_tamper():
    v = Vault(Fernet.generate_key().decode(), 3600)
    token = v.seal(gac_session={"token": "t"}, region="PH", selected_vin=None, signed_in_at=time.time(), vehicles=[])
    assert v.open(token)["region"] == "PH"
    assert v.open(token[:-2] + "AA") is None
    assert Vault(Fernet.generate_key().decode(), 3600).open(token) is None   # other key


def test_vault_expired_sign_in_rejected():
    v = Vault(Fernet.generate_key().decode(), 3600)
    token = v.seal(gac_session={"token": "t"}, region="PH", selected_vin=None,
                   signed_in_at=time.time() - 7200, vehicles=[])
    assert v.open(token) is None


def test_vault_disabled_without_key(browser):
    browser.sign_in()
    assert browser.c.cookies.get("aion_vault") is None


def test_restart_restores_session_from_vault(app_factory):
    key = Fernet.generate_key().decode()
    first = Browser(app_factory(encryption_key=key))
    try:
        first.sign_in()
        vault_cookie = first.c.cookies.get("aion_vault")
        assert vault_cookie and TEST_VIN not in vault_cookie and "iov-token" not in vault_cookie
    finally:
        first.close()

    # A new app instance = a server restart; it has no in-memory sessions.
    second = Browser.__new__(Browser)
    from fastapi.testclient import TestClient

    second.c = TestClient(app_factory(encryption_key=key), base_url="https://testserver")
    second.c.__enter__()
    try:
        second.c.cookies.set("aion_vault", vault_cookie)
        s = second.c.get("/api/session").json()
        assert s["authenticated"] is True and s["vehicle_selected"] is True
        restored = FakeClient.instances[-1]
        assert restored.session.token == "iov-token"
        diag = second.c.get("/api/diagnostics").json()
        assert diag["restored_from_vault"] is True
    finally:
        second.c.__exit__(None, None, None)


def test_vault_from_other_server_key_ignored(app_factory):
    first = Browser(app_factory(encryption_key=Fernet.generate_key().decode()))
    try:
        first.sign_in()
        cookie = first.c.cookies.get("aion_vault")
    finally:
        first.close()
    from fastapi.testclient import TestClient

    with TestClient(app_factory(encryption_key=Fernet.generate_key().decode()), base_url="https://testserver") as c:
        c.cookies.set("aion_vault", cookie)
        assert c.get("/api/session").json()["authenticated"] is False


def test_logout_deletes_vault(app_factory):
    b = Browser(app_factory(encryption_key=Fernet.generate_key().decode()))
    try:
        b.sign_in()
        assert b.c.cookies.get("aion_vault")
        r = b.post("/api/auth/logout")
        assert "aion_vault=" in r.headers.get("set-cookie", "")
        assert b.c.cookies.get("aion_vault") is None
    finally:
        b.close()
