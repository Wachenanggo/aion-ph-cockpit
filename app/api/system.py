"""Health and readiness probes and version information (no session needed)."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .. import __version__
from .._vendor import LIBRARY_COMMIT, LIBRARY_VERSION

router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    checks: dict[str, bool] = {}
    try:
        from .._vendor.gac_connect.keys import load_material

        load_material()
        checks["key_material"] = True
    except Exception:
        checks["key_material"] = False
    try:
        folder = Path(os.environ["GAC_CONNECT_LIMITS"]).parent
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder):
            pass
        checks["limits_writable"] = True
    except Exception:
        checks["limits_writable"] = False
    checks["static_files"] = (request.app.state.settings.static_dir / "index.html").is_file()
    ok = all(checks.values())
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks},
                        status_code=200 if ok else 503)


@router.get("/api/version")
async def version() -> dict:
    return {"app": __version__, "gac_connect_library": LIBRARY_VERSION, "library_commit": LIBRARY_COMMIT[:12]}
