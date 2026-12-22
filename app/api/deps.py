"""Request dependencies: the caller's session, CSRF and origin checks, client IP."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from ..errors import AppError
from ..security.rate_limit import RateLimited
from ..security.sessions import AppSession


def client_ip(request: Request) -> str:
    hops = request.app.state.settings.trusted_proxy_hops
    xff = request.headers.get("x-forwarded-for")
    if hops and xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-hops] if len(parts) >= hops else parts[0]
    return request.client.host if request.client else "unknown"


def current_session(request: Request) -> AppSession:
    s = getattr(request.state, "app_session", None)
    if s is None:
        raise AppError(401, "no_session", "Your session has expired. Reload the app.")
    return s


def _same_origin(request: Request, value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return parts.netloc.lower() == host.lower() and parts.scheme in {"http", "https"}


def csrf_session(request: Request) -> AppSession:
    """For every state-changing request: a live session, matching CSRF token, same origin."""
    s = current_session(request)
    origin = request.headers.get("origin")
    if origin is not None and not _same_origin(request, origin):
        raise AppError(403, "bad_origin", "Cross-site request refused.")
    if origin is None:
        referer = request.headers.get("referer")
        if referer is not None and not _same_origin(request, referer):
            raise AppError(403, "bad_origin", "Cross-site request refused.")
    if not s.check_csrf(request.headers.get("x-csrf-token")):
        raise AppError(403, "csrf_failed", "Security token missing or invalid. Reload the app.")
    return s


def limit(request: Request, bucket: str, value: str) -> None:
    try:
        request.app.state.rate_limiter.hit(bucket, value)
    except RateLimited as err:
        raise AppError(429, "rate_limited", f"Too many attempts. Wait about {err.retry_after} seconds and try again.",
                       retry_after=err.retry_after) from None
