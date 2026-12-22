"""Health, readiness, static files, PWA manifest, service worker, vendoring integrity."""
from __future__ import annotations

import hashlib
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"


def test_healthz(browser):
    r = browser.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_readyz(browser):
    r = browser.get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"] == {"key_material": True, "limits_writable": True, "static_files": True}


def test_version(browser):
    v = browser.get("/api/version").json()
    assert v["gac_connect_library"] == "0.5.1"


@pytest.mark.parametrize("path,ctype", [
    ("/", "text/html"), ("/offline.html", "text/html"), ("/static/app.js", "javascript"),
    ("/static/styles.css", "text/css"), ("/sw.js", "javascript"),
    ("/manifest.webmanifest", "application/manifest+json"), ("/static/icons/icon-192.png", "image/png"),
    ("/static/icons/icon-512.png", "image/png"), ("/apple-touch-icon.png", "image/png"), ("/favicon.ico", "image"),
])
def test_static_files_load(browser, path, ctype):
    r = browser.get(path)
    assert r.status_code == 200 and ctype in r.headers["content-type"]


def test_manifest_valid():
    m = json.loads((STATIC / "manifest.webmanifest").read_text())
    for key in ("name", "short_name", "start_url", "scope", "display", "icons", "theme_color", "background_color"):
        assert key in m
    assert m["display"] == "standalone" and m["start_url"] == "/"
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes
    assert any(i.get("purpose") == "maskable" for i in m["icons"])
    for icon in m["icons"]:
        assert (STATIC / icon["src"].removeprefix("/static/")).is_file()


def test_icons_have_declared_sizes():
    from PIL import Image

    for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180)):
        with Image.open(STATIC / "icons" / name) as img:
            assert img.size == (size, size)


def test_service_worker_never_caches_api():
    sw = (STATIC / "sw.js").read_text()
    assert 'url.pathname.startsWith("/api/")' in sw
    shell = re.search(r"const SHELL = \[(.*?)\];", sw, re.S).group(1)
    assert "/api" not in shell
    for path in re.findall(r'"([^"]+)"', shell):
        target = "index.html" if path == "/" else path.removeprefix("/static/").lstrip("/")
        assert (STATIC / target).is_file(), path


def test_sw_served_with_no_cache(browser):
    assert browser.get("/sw.js").headers["cache-control"] == "no-cache"


def test_index_has_ios_pwa_meta_and_no_inline_script():
    html = (STATIC / "index.html").read_text()
    assert 'name="apple-mobile-web-app-capable"' in html
    assert 'rel="apple-touch-icon"' in html
    assert 'rel="manifest"' in html
    assert "viewport-fit=cover" in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline scripts would violate the CSP"
    assert "style=" not in html


def test_frontend_never_stores_credentials():
    js = (STATIC / "app.js").read_text()
    for forbidden in ("sessionStorage", "indexedDB", "document.cookie"):
        assert forbidden not in js
    # Device storage holds two preferences under fixed keys: the appearance (auto/light/dark) and the
    # chosen vehicle profile per opaque vehicle id. Nothing about the account, the session or the car's data.
    uses = re.findall(r"localStorage\.(\w+)\(([^,)]*)", js)
    assert uses, "theme preference should be remembered"
    assert {(m, arg.strip()) for m, arg in uses} == {("getItem", "THEME_KEY"), ("setItem", "THEME_KEY"),
                                                    ("getItem", "PROFILE_KEY"), ("setItem", "PROFILE_KEY")}
    assert 'const THEME_KEY = "aion-ph-theme";' in js
    assert 'const PROFILE_KEY = "aion-ph-vehicle-profile";' in js
    # The profile map is keyed by the server's opaque vehicle id, never the VIN.
    store = js[js.index("function rememberProfile"):js.index("async function loadFeatures")]
    assert "state.vehicle.id" in store and "vin" not in store.lower()


def test_session_conflict_warning_shown_before_sign_in():
    html = (STATIC / "index.html").read_text()
    start = html.index('id="view-start"')
    assert "sign the official GAC app out" in html[start:html.index('id="view-captcha"')]


def test_vendored_library_unmodified():
    prov = json.loads((ROOT / "app" / "_vendor" / "provenance.json").read_text())
    vendor = ROOT / "app" / "_vendor"
    for name, digest in prov["sha256"].items():
        if name == "__init__.py":
            continue
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
    assert "MIT License" in (vendor / "gac_connect" / "LICENSE").read_text()


def test_page_assets_are_versioned_with_the_release():
    # The page must never run a script from an older release: asset URLs carry the version,
    # and the service worker fetches the shell network-first.
    from app import __version__
    html = (STATIC / "index.html").read_text()
    assert f'href="/static/styles.css?v={__version__}"' in html
    assert f'src="/static/app.js?v={__version__}"' in html
    sw = (STATIC / "sw.js").read_text()
    assert f'const VERSION = "aion-ph-v{__version__}";' in sw
    assert "cached || network" not in sw


def test_script_knows_its_release_and_page_is_always_revalidated(browser):
    from app import __version__
    client = browser.c
    js = (STATIC / "app.js").read_text()
    assert f'const APP_VERSION = "{__version__}";' in js
    assert "reloadIfOutdated(v.app)" in js
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get(f"/static/app.js?v={__version__}").headers
