"""Server-side browser sessions and the optional encrypted credential vault.

* The browser holds only an opaque random session id in an HttpOnly cookie.
  GAC tokens, the selected vehicle and the pending sign-in stay on the server.
* Each browser session owns its own ``GacClient``, so one user's credentials or
  vehicle data can never be reached through another user's session id.
* Sessions end after ``SESSION_IDLE_MINUTES`` of inactivity or
  ``SESSION_ABSOLUTE_HOURS`` after sign-in, whichever comes first.
* With ``ENCRYPTION_KEY`` set, the GAC token pair is also kept in a second
  HttpOnly cookie encrypted with Fernet (AES-128-CBC + HMAC-SHA256), so a sign-in
  survives a server restart (Render's free plan sleeps and restarts often). The
  vault is only read when the server has no live session for the browser.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

SESSION_COOKIE = "aion_sid"
VAULT_COOKIE = "aion_vault"


@dataclass
class PendingLogin:
    region: str
    mobile_local: str
    e164: str
    started: float = field(default_factory=time.time)
    puzzle_attempts: int = 1
    sms_sent: bool = False
    verify_attempts: int = 0


@dataclass
class TrackedCommand:
    name: str
    vin: str
    gac_session_id: str | None
    started: float = field(default_factory=time.time)
    state: str = "accepted"   # accepted | executing | succeeded | failed | unknown
    detail: str | None = None
    code: str | None = None   # GAC's result code for the vehicle's answer


@dataclass
class AppSession:
    id: str
    csrf: str
    created: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    signed_in_at: float | None = None
    client: Any = None                     # GacClient once a sign-in starts
    pending: PendingLogin | None = None
    vehicles: dict[str, Any] = field(default_factory=dict)   # opaque id -> Vehicle
    selected: str | None = None
    capabilities: Any = None               # gac_connect.Capabilities
    capability_ranges: dict[str, tuple[int, ...]] = field(default_factory=dict)
    capability_source: str = "unavailable"  # vehicle_list | unavailable
    capability_raw: dict | None = None     # the car's capability reply as read, for the probe only
    alerts_cache: tuple[float, list] | None = None   # (read at, sanitized alerts)
    plans_cache: tuple[float, list] | None = None    # (read at, departure plans)
    last_status: Any = None
    last_status_at: float | None = None    # wall clock of the last successful live read
    last_position: dict | None = None
    last_ok_at: float | None = None
    last_error: str | None = None
    last_error_at: float | None = None
    commands: dict[str, TrackedCommand] = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)   # this session's live readings, oldest first
    vault_pair: tuple[str | None, str | None] | None = None   # credential pair last written to the vault
    restored_from_vault: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    command_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def signed_in(self) -> bool:
        return self.signed_in_at is not None and self.client is not None

    def check_csrf(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(self.csrf.encode(), token.encode())

    def touch(self) -> None:
        self.last_seen = time.time()

    def add_reading(self, point: dict, limit: int = 120) -> None:
        """Keep the last readings. A repeat of the newest reading (same car timestamp and values) is dropped."""
        keys = ("vehicle_updated_at", "soc_percent", "range_km", "odometer_km", "charging")
        if self.history and all(self.history[-1].get(k) == point.get(k) for k in keys):
            return
        self.history.append(point)
        del self.history[:-limit]

    def record_ok(self) -> None:
        self.last_ok_at = time.time()

    def record_error(self, message: str) -> None:
        self.last_error = message
        self.last_error_at = time.time()


class SessionManager:
    def __init__(self, *, idle_seconds: int, absolute_seconds: int, max_sessions: int) -> None:
        self.idle_seconds = idle_seconds
        self.absolute_seconds = absolute_seconds
        self.max_sessions = max_sessions
        self._sessions: dict[str, AppSession] = {}

    def __len__(self) -> int:
        return len(self._sessions)

    def _expired(self, s: AppSession, now: float) -> bool:
        if now - s.last_seen > self.idle_seconds:
            return True
        start = s.signed_in_at or s.created
        return now - start > self.absolute_seconds

    def get(self, sid: str | None) -> AppSession | None:
        if not sid or len(sid) > 128:
            return None
        s = self._sessions.get(sid)
        if s is None:
            return None
        if self._expired(s, time.time()):
            self._sessions.pop(sid, None)
            return None
        return s

    def create(self) -> AppSession:
        self.sweep()
        if len(self._sessions) >= self.max_sessions:
            # Drop the least recently used session that is not signed in, else the oldest.
            victims = sorted(self._sessions.values(), key=lambda s: (s.signed_in, s.last_seen))
            self._sessions.pop(victims[0].id, None)
        s = AppSession(id=secrets.token_urlsafe(32), csrf=secrets.token_urlsafe(32))
        self._sessions[s.id] = s
        return s

    def destroy(self, sid: str) -> None:
        self._sessions.pop(sid, None)

    def sweep(self) -> int:
        now = time.time()
        dead = [sid for sid, s in self._sessions.items() if self._expired(s, now)]
        for sid in dead:
            self._sessions.pop(sid, None)
        return len(dead)

    def clear(self) -> None:
        self._sessions.clear()


class Vault:
    """Encrypts the GAC session for the optional restart-surviving cookie."""

    VERSION = 1

    def __init__(self, key: str | None, max_age_seconds: int) -> None:
        self._fernet = Fernet(key.encode()) if key else None
        self.max_age = max_age_seconds

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def seal(self, *, gac_session: dict, region: str, selected_vin: str | None, signed_in_at: float,
             vehicles: list[dict]) -> str:
        if self._fernet is None:
            raise RuntimeError("the vault is disabled (no ENCRYPTION_KEY)")
        payload = {"v": self.VERSION, "region": region, "session": gac_session,
                   "vin": selected_vin, "signed_in_at": signed_in_at, "vehicles": vehicles}
        return self._fernet.encrypt(json.dumps(payload, separators=(",", ":")).encode()).decode()

    def open(self, token: str | None) -> dict | None:
        if not self._fernet or not token or len(token) > 8192:
            return None
        try:
            raw = self._fernet.decrypt(token.encode(), ttl=self.max_age)
            data = json.loads(raw)
        except (InvalidToken, ValueError):
            return None
        if not isinstance(data, dict) or data.get("v") != self.VERSION or not isinstance(data.get("session"), dict):
            return None
        signed_in_at = data.get("signed_in_at")
        if not isinstance(signed_in_at, (int, float)) or time.time() - signed_in_at > self.max_age:
            return None
        return data
