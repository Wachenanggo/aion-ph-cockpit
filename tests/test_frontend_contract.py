"""Static checks that the dashboard script and markup agree, and that the page stays CSP-safe.

These run without a browser: every element the script looks up must exist, every navigation
target must exist, and the script must not build HTML strings or use inline styles.
"""
from __future__ import annotations

import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "styles.css").read_text(encoding="utf-8")


def _html_ids() -> set[str]:
    return set(re.findall(r'\bid="([^"]+)"', HTML))


def test_every_element_the_script_looks_up_exists():
    looked_up = set(re.findall(r'\$\("([^"]+)"\)', JS))
    looked_up |= set(re.findall(r"querySelector\(\"#([^\"]+)\"\)", JS))
    missing = sorted(looked_up - _html_ids())
    assert not missing, f"script references ids missing from index.html: {missing}"


def test_navigation_targets_exist():
    targets = set(re.findall(r'href="#([a-z\-]+)"', HTML))
    targets |= set(re.findall(r'data-nav="([a-z\-]+)"', HTML))
    ids = _html_ids()
    missing = sorted(t for t in targets if t not in ids and t not in {"main"})
    assert not missing, f"navigation points at missing sections: {missing}"


def test_nav_sections_have_a_page_section_each():
    for section in ("home", "charging", "climate", "access", "trips", "location", "reports",
                    "diagnostics", "terminal", "settings"):
        assert f'id="{section}"' in HTML, section


def test_quick_commands_are_terminal_commands():
    quick = set(re.findall(r'data-cmd="([a-z]+)"', HTML))
    assert quick == {"status", "charging", "battery", "climate", "tyres", "capabilities", "diagnostics", "export"}
    for cmd in quick:
        assert f'"{cmd}"' in JS or f"{cmd}:" in JS or f"'{cmd}'" in JS or f"name === \"{cmd}\"" in JS


def test_script_builds_no_html_strings():
    # All text goes through textContent or put(): no innerHTML, no document.write, no eval.
    for forbidden in ("innerHTML", "outerHTML", "document.write", "eval(", "insertAdjacentHTML"):
        assert forbidden not in JS, forbidden


def test_no_inline_styles_in_markup_or_script_templates():
    assert "style=" not in HTML
    assert 'style="' not in JS and "style='" not in JS


def test_no_decorative_emoji_icons_in_dashboard():
    dashboard = HTML[HTML.index('id="view-dashboard"'):]
    for glyph in ("⌂", "ϟ", "❋", "▣", "↗", "⌖", "◷", "⌁", "›_", "⇩", "♧", "⚙"):
        assert glyph not in dashboard, glyph


def test_sprite_symbols_cover_every_icon_reference():
    symbols = set(re.findall(r'<symbol id="(i-[a-z]+)"', HTML))
    used = set(re.findall(r'href="#(i-[a-z]+)"', HTML)) | set(re.findall(r'"#(i-[a-z]+)"', JS))
    assert used <= symbols, sorted(used - symbols)


def test_terminal_is_read_only_in_script():
    # The only network calls the terminal makes are GETs through api(), with fixed paths.
    paths = set(re.findall(r'"(/api/[a-z/]+)"', JS))
    assert paths <= {"/api/vehicle/status", "/api/vehicle/capabilities", "/api/diagnostics", "/api/vehicles",
                     "/api/session", "/api/version", "/api/vehicles/select", "/api/vehicle/commands",
                     "/api/vehicle/commands/", "/api/reconnect", "/api/auth/start", "/api/auth/puzzle",
                     "/api/auth/puzzle/new", "/api/auth/verify", "/api/auth/cancel", "/api/auth/logout"}


def test_css_defines_palette_as_variables():
    for name, value in {"--bg": "#0B1215", "--bg-2": "#0D191D", "--card": "#121C21", "--card-2": "#17262B",
                        "--border": "#1F363D", "--cyan": "#00D8D6", "--cyan-2": "#00AEB5", "--ok": "#2ECC71",
                        "--warn": "#F1C40F", "--bad": "#E74C3C", "--text": "#F2F7F7", "--muted": "#94A9AD"}.items():
        assert re.search(rf"{re.escape(name)}:\s*{value}", CSS, re.I), name


def test_css_uses_variables_not_scattered_hex_colours():
    body = CSS[CSS.index("/* ---------- forms"):]          # the palette block itself may hold hex values
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", body), "hex colour outside the :root palette"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_script_parses():
    subprocess.run(["node", "--check", str(STATIC / "app.js")], check=True, capture_output=True)
