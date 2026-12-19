"""Validated runtime configuration, read once from environment variables.

Nothing secret has a default. In production (``APP_ENV=production``) the app
refuses to start without a strong ``SESSION_SECRET``; ``ENCRYPTION_KEY`` is
optional and only enables the encrypted "stay signed in" cookie.
"""
from __future__ import annotations

import base64
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# The vendored library keeps its request-budget record in a file. Point it at a
# writable location before the library is imported anywhere.
# The Docker image sets GAC_CONNECT_LIMITS to a directory owned by the app user.
_UID = os.getuid() if hasattr(os, "getuid") else "user"
os.environ.setdefault("GAC_CONNECT_LIMITS", str(Path(tempfile.gettempdir()) / f"gac-connect-{_UID}" / "limits.json"))


class ConfigError(RuntimeError):
    """The environment does not describe a safe, usable configuration."""


_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{name} must be true or false")


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


def _phones(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    out = set()
    for item in raw.split(","):
        item = re.sub(r"[\s()-]", "", item)
        if not item:
            continue
        if not re.fullmatch(r"\+[1-9][0-9]{6,14}", item):
            raise ConfigError("ALLOWED_PHONES must be a comma-separated list of E.164 numbers, e.g. +639171234567")
        out.add(item)
    return frozenset(out)


@dataclass(frozen=True)
class Settings:
    app_env: str = "development"
    session_secret: str = ""
    encryption_key: str | None = None
    region: str = "PH"
    allowed_regions: tuple[str, ...] = ("PH",)
    allowed_phones: frozenset[str] = field(default_factory=frozenset)
    cookie_secure: bool = True
    session_idle_minutes: int = 720
    session_absolute_hours: int = 168
    max_sessions: int = 200
    trusted_proxy_hops: int = 1
    status_min_interval: int = 30
    log_level: str = "INFO"
    gac_app_version: str | None = None
    static_dir: Path = Path(__file__).parent / "static"

    @property
    def production(self) -> bool:
        return self.app_env == "production"

    @property
    def persistence_enabled(self) -> bool:
        return bool(self.encryption_key)


def load_settings() -> Settings:
    from ._vendor.gac_connect.const import REGIONS  # after GAC_CONNECT_LIMITS is set

    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    if app_env not in {"development", "test", "production"}:
        raise ConfigError("APP_ENV must be development, test or production")

    secret = os.environ.get("SESSION_SECRET", "")
    if app_env == "production" and len(secret) < 32:
        raise ConfigError("SESSION_SECRET must be set to at least 32 random characters in production")
    if not secret:
        # Development/test only: a per-process secret, so nothing predictable is used.
        secret = base64.urlsafe_b64encode(os.urandom(32)).decode()

    key = os.environ.get("ENCRYPTION_KEY") or None
    if key is not None:
        try:
            from cryptography.fernet import Fernet

            Fernet(key.encode())
        except Exception:
            raise ConfigError("ENCRYPTION_KEY must be a Fernet key (32 url-safe base64-encoded bytes)") from None

    region = os.environ.get("GAC_REGION", "PH").strip().upper()
    if region not in REGIONS:
        raise ConfigError(f"GAC_REGION {region!r} is not a known GAC region")
    allowed = tuple(
        r.strip().upper() for r in os.environ.get("GAC_ALLOWED_REGIONS", region).split(",") if r.strip()
    )
    unknown = [r for r in allowed if r not in REGIONS]
    if unknown or region not in allowed:
        raise ConfigError("GAC_ALLOWED_REGIONS must list known regions and include GAC_REGION")

    log_level = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
    if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError("LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")

    app_version = os.environ.get("GAC_APP_VERSION") or None
    if app_version is not None and not re.fullmatch(r"[0-9A-Za-z._-]{1,32}", app_version):
        raise ConfigError("GAC_APP_VERSION must be a short version string such as 2.0.35")

    return Settings(
        app_env=app_env,
        session_secret=secret,
        encryption_key=key,
        region=region,
        allowed_regions=allowed,
        allowed_phones=_phones(os.environ.get("ALLOWED_PHONES")),
        cookie_secure=_bool("COOKIE_SECURE", True),
        session_idle_minutes=_int("SESSION_IDLE_MINUTES", 720, 5, 10080),
        session_absolute_hours=_int("SESSION_ABSOLUTE_HOURS", 168, 1, 720),
        max_sessions=_int("MAX_SESSIONS", 200, 1, 10000),
        trusted_proxy_hops=_int("TRUSTED_PROXY_HOPS", 1, 0, 5),
        status_min_interval=_int("STATUS_MIN_INTERVAL", 30, 30, 3600),
        log_level=log_level,
        gac_app_version=app_version,
    )
