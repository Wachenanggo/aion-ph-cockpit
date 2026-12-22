"""AION PH Cockpit: FastAPI application factory."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__
from .config import Settings, load_settings
from .errors import AppError
from .logging_setup import configure_logging
from .security.rate_limit import RateLimiter
from .security.sessions import SESSION_COOKIE, VAULT_COOKIE, SessionManager, Vault
from .services.gac_service import GacService

_LOGGER = logging.getLogger("app")

_REVALIDATE = frozenset({"/", "/sw.js", "/offline.html", "/manifest.webmanifest"})
_UNVERSIONED = frozenset({"/static/app.js", "/static/styles.css"})

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; manifest-src 'self'; worker-src 'self'; font-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


def _cookie_args(settings: Settings, max_age: int) -> dict[str, Any]:
    return {"httponly": True, "secure": settings.cookie_secure, "samesite": "strict", "path": "/",
            "max_age": max_age}


class SessionMiddleware(BaseHTTPMiddleware):
    """Attaches the caller's server-side session to /api requests and maintains cookies."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        app = request.app
        settings: Settings = app.state.settings
        manager: SessionManager = app.state.sessions
        vault: Vault = app.state.vault
        s = manager.get(request.cookies.get(SESSION_COOKIE))
        created = False
        vault_cookie = request.cookies.get(VAULT_COOKIE) if vault.enabled else None
        if s is None and vault_cookie:
            # Parallel requests after a restart must share one restored session, or two
            # clients could spend the same single-use refresh token.
            restored = app.state.restored.get(hashlib.sha256(vault_cookie.encode()).hexdigest())
            s = manager.get(restored)
            created = s is not None
        if s is None:
            s = manager.create()
            created = True
            data = vault.open(vault_cookie) if vault_cookie else None
            if data is not None:
                if len(app.state.restored) > 1000:
                    app.state.restored.clear()
                app.state.restored[hashlib.sha256(vault_cookie.encode()).hexdigest()] = s.id
                try:
                    if await app.state.gac.restore(s, data):
                        _LOGGER.info("session restored from encrypted cookie")
                except Exception as err:  # a damaged vault must never break the request
                    _LOGGER.warning("vault restore failed: %s", type(err).__name__)
        s.touch()
        request.state.app_session = s
        response = await call_next(request)
        if getattr(request.state, "logged_out", False):
            return response
        if created:
            response.set_cookie(SESSION_COOKIE, s.id, **_cookie_args(settings, settings.session_absolute_hours * 3600))
        if vault.enabled and s.signed_in:
            from ._vendor.gac_connect.session import credential_pair

            pair = credential_pair(s.client.session)
            if pair != s.vault_pair and pair[0]:
                vehicles = [{"vin": v.vin, "model": v.model, "plate": v.plate, "color": v.color,
                             "default": v.default} for v in s.vehicles.values()]
                selected = s.vehicles[s.selected].vin if s.selected in s.vehicles else None
                token = vault.seal(gac_session=s.client.session.to_dict(), region=s.client.region,
                                   selected_vin=selected, signed_in_at=s.signed_in_at, vehicles=vehicles)
                remaining = max(60, int(vault.max_age - (time.time() - s.signed_in_at)))
                response.set_cookie(VAULT_COOKIE, token, **_cookie_args(settings, remaining))
                s.vault_pair = pair
        elif vault.enabled and not s.signed_in and request.cookies.get(VAULT_COOKIE) and not created:
            response.delete_cookie(VAULT_COOKIE, path="/")
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        rid = secrets.token_hex(6)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            _LOGGER.exception("unhandled error", extra={"request_id": rid, "path": request.url.path})
            response = JSONResponse({"error": {"code": "internal_error", "message": "Something went wrong."}},
                                    status_code=500)
        h = response.headers
        h["Content-Security-Policy"] = CSP
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["X-Request-ID"] = rid
        if request.app.state.settings.cookie_secure:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        path = request.url.path
        if path.startswith("/api/") or path in {"/healthz", "/readyz"}:
            h["Cache-Control"] = "no-store"
        elif path in _REVALIDATE or (path in _UNVERSIONED and not request.url.query):
            # The page, the worker and unversioned asset URLs must be checked with the server on every
            # load, so a browser never runs an older release's script against a newer page.
            h["Cache-Control"] = "no-cache"
        duration = round((time.perf_counter() - start) * 1000, 1)
        if path.startswith("/api/"):
            _LOGGER.info("request", extra={"request_id": rid, "method": request.method, "path": path,
                                           "status": response.status_code, "duration_ms": duration})
        return response


async def _sweeper(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(300)
        removed = app.state.sessions.sweep()
        if removed:
            _LOGGER.info("expired %d sessions", removed)


def create_app(settings: Settings | None = None, *, client_factory: Callable[..., Any] | None = None,
               http_session: aiohttp.ClientSession | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level)
    holder: dict[str, aiohttp.ClientSession | None] = {"http": http_session}

    def http() -> aiohttp.ClientSession:
        if holder["http"] is None:
            # Pooled connections, bounded per host; per-request timeouts are set by the library.
            holder["http"] = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=20, limit_per_host=8,
                                                                                 ttl_dns_cache=300))
        return holder["http"]

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        Path(os.environ["GAC_CONNECT_LIMITS"]).parent.mkdir(parents=True, exist_ok=True)
        task = asyncio.create_task(_sweeper(app))
        _LOGGER.info("starting AION PH Cockpit %s (env=%s, region=%s, vault=%s)", __version__,
                     settings.app_env, settings.region, "on" if settings.persistence_enabled else "off")
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            if holder["http"] is not None and http_session is None:
                await holder["http"].close()
            app.state.sessions.clear()
            _LOGGER.info("shutdown complete")

    app = FastAPI(title="AION PH Cockpit", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.sessions = SessionManager(idle_seconds=settings.session_idle_minutes * 60,
                                        absolute_seconds=settings.session_absolute_hours * 3600,
                                        max_sessions=settings.max_sessions)
    app.state.vault = Vault(settings.encryption_key, settings.session_absolute_hours * 3600)
    app.state.rate_limiter = RateLimiter()
    app.state.restored = {}
    app.state.gac = GacService(settings, http, client_factory)

    app.add_middleware(SessionMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(AppError)
    async def _app_error(request: Request, err: AppError) -> JSONResponse:
        headers = {"Retry-After": str(err.retry_after)} if err.retry_after else None
        return JSONResponse(err.body(), status_code=err.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, err: RequestValidationError) -> JSONResponse:
        # Field names only; never echo the submitted values back.
        fields = sorted({".".join(str(p) for p in e.get("loc", ())[1:]) for e in err.errors()})
        return JSONResponse({"error": {"code": "invalid_request", "message": "Invalid request.",
                                       "fields": fields}}, status_code=422)

    from .api import auth, system, vehicles

    app.include_router(system.router)
    app.include_router(auth.router)
    app.include_router(vehicles.router)

    static = settings.static_dir
    app.mount("/static", StaticFiles(directory=static), name="static")

    def _file(name: str, media: str | None = None) -> Callable:
        async def handler() -> FileResponse:
            return FileResponse(static / name, media_type=media)
        return handler

    app.get("/", include_in_schema=False)(_file("index.html", "text/html"))
    app.get("/offline.html", include_in_schema=False)(_file("offline.html", "text/html"))
    app.get("/sw.js", include_in_schema=False)(_file("sw.js", "application/javascript"))
    app.get("/manifest.webmanifest", include_in_schema=False)(_file("manifest.webmanifest",
                                                                     "application/manifest+json"))
    app.get("/favicon.ico", include_in_schema=False)(_file("icons/favicon.ico", "image/x-icon"))
    app.get("/apple-touch-icon.png", include_in_schema=False)(_file("icons/apple-touch-icon.png", "image/png"))
    return app


def get_app() -> FastAPI:  # uvicorn --factory entry point
    return create_app()
