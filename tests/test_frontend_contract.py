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
    assert quick == {"status", "charging", "battery", "climate", "tyres", "capabilities", "diagnostics", "export",
                     "alerts", "keys", "raw"}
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
                     "/api/auth/puzzle/new", "/api/auth/verify", "/api/auth/cancel", "/api/auth/logout",
                     "/api/vehicle/raw", "/api/vehicle/raw/capabilities", "/api/vehicle/alerts",
                     "/api/vehicle/features"}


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


def test_light_theme_is_defined_only_as_variables():
    # Both ways into the light palette (device preference and explicit choice) set the same variables.
    assert '@media (prefers-color-scheme: light)' in CSS and ':root[data-theme="light"]' in CSS
    head = CSS[:CSS.index("/* ---------- forms")]
    media = head[head.index("@media (prefers-color-scheme: light)"):head.index(':root[data-theme="light"]')]
    explicit = head[head.index(':root[data-theme="light"]'):]
    names = lambda block: set(re.findall(r"(--[a-z0-9-]+):", block))  # noqa: E731
    assert names(media) == names(explicit) and "--cyan" in names(media) and "--bg" in names(media)


def test_theme_controls_exist_and_are_wired():
    assert 'id="btn-theme"' in HTML
    assert set(re.findall(r'data-theme-choice="([a-z]+)"', HTML)) == {"auto", "light", "dark"}
    assert "setTheme(" in JS and "applyTheme(" in JS


def test_chart_metrics_match_history_fields():
    metrics = set(re.findall(r'data-metric="([a-z_0-9]+)"', HTML))
    assert metrics == {"range_km", "soc_percent", "trip_consumption_kwh_100km"}
    from app._vendor.gac_connect.models import VehicleStatus
    from app.services.vehicle_view import reading_point
    point = reading_point(VehicleStatus.from_results({}, online=None, updated_ms=None), 0.0)
    assert metrics <= set(point)


def test_compact_nav_has_five_slots_and_a_more_sheet_with_the_rest():
    bottom = HTML[HTML.index('class="bottom-nav"'):HTML.index('id="more-sheet"')]
    sheet = HTML[HTML.index('id="more-sheet"'):HTML.index("</section>", HTML.index('id="more-sheet"'))]
    in_bottom = set(re.findall(r'data-nav="([a-z]+)"', bottom))
    in_sheet = set(re.findall(r'data-nav="([a-z]+)"', sheet))
    assert len(in_bottom) == 4 and 'id="btn-more"' in bottom
    assert in_bottom | in_sheet == {"home", "charging", "climate", "access", "trips", "location", "reports",
                                    "diagnostics", "terminal", "settings"}


def test_charge_history_never_shows_invented_energy_or_type():
    body = JS[JS.index("function renderHistory"):JS.index("function renderCoverage")]
    assert "energy_kwh" not in body and "charge_type" not in body
    # The list says plainly that energy and AC/DC are not reported instead of showing a value.
    assert "Energy and AC/DC are not reported by the car." in HTML


def test_probe_commands_take_one_checked_argument():
    # Typed arguments are checked against a short pattern and never become part of a request path.
    assert "const ARG_RE = /^[a-z0-9_.-]{1,40}$/i;" in JS
    body = JS[JS.index("async function runCommand"):JS.index("async function cmdRaw")]
    assert "ARG_RE.test(args[0])" in body and "args.length > 1" in body
    for fn in ("cmdRaw", "cmdKeys", "cmdFind", "cmdAlerts", "cmdCapabilities"):
        seg = JS[JS.index("async function " + fn):]
        seg = seg[:seg.index("\n  }\n")]
        assert "+ arg" not in seg.split("api(")[-1][:60] and "method:" not in seg


def test_access_tiles_send_only_available_actions():
    tile = JS[JS.index("function accTile"):JS.index("function renderAccess")]
    assert 'usable = info && info.state === "available"' in tile
    assert "el.disabled = !usable;" in tile
    assert "if (usable) el.addEventListener(\"click\", () => sendCommand(action, info));" in tile
    body = JS[JS.index("function renderAccess"):JS.index("function renderLocation")]
    assert "const tile = accTile;" in body
    # Horn and flash live in Quick Controls only: one button per action.
    assert "horn_on" not in body and "flash_on" not in body


def test_each_vehicle_action_has_one_button():
    # Each action name appears once among the dashboard's button builders.
    for action in ("horn_on", "flash_on", "tailgate_open", "sunroof_open", "charger_unlock"):
        uses = re.findall(r'"' + action + r'"', JS)
        assert len(uses) == 1, (action, len(uses))
    assert '"climate_fan"' not in JS


def test_range_shows_one_car_figure_without_a_dead_standard_switch():
    assert "data-range-mode" not in HTML and "setRangeMode" not in JS
    assert "Car's estimate" in HTML


def test_quick_controls_never_invent_hazard_headlight_or_locator_commands():
    quick = JS[JS.index("function renderQuick"):JS.index("function renderSeats")]
    assert '"horn_on"' in quick and '"flash_on"' in quick
    for name in ("Hazard lights", "Headlights", "Locate"):
        line = next(ln for ln in quick.splitlines() if f'"{name}"' in ln)
        assert ", null, null," in line or line.rstrip().endswith("null, null,"), name
    assert "hazard_on" not in JS and "headlights_on\"" not in JS and "locate_on" not in JS


def test_seat_buttons_only_for_seats_the_car_lists():
    seats = JS[JS.index("function renderSeats"):JS.index("function renderClimateMore")]
    assert 'if (!info || info.state !== "available") { missing.push(names[n]); return; }' in seats


def test_charge_current_limit_is_never_a_control():
    assert "charge_limit" not in JS and "set_current" not in JS
    charge = JS[JS.index("function renderChargeControls"):JS.index("function renderPrecondition")]
    assert '"Not available"' in charge


def test_ended_gac_session_is_not_shown_as_no_alerts():
    alerts = JS[JS.index("function renderAlerts"):JS.index("const NAV_SECTIONS")]
    expired = alerts[:alerts.index("const n = a.items.length;")]
    assert 'a.state === "session_expired"' in expired and "return;" in expired
    assert "No alerts" not in expired
    assert 'id="btn-auth-signin"' in HTML and 'id="btn-auth-retry"' in HTML


def test_button_shows_confirmed_only_on_the_vehicles_success():
    # "done" is passed to setAct in one place only, and that place checks the vehicle's answer.
    assert len(re.findall(r'setAct\([^;]*"done"', JS)) == 1
    assert 'setAct(state.act.key, r.state === "succeeded" ? "done"' in JS
    assert "prefers-reduced-motion" in (STATIC / "styles.css").read_text()


def test_temperature_and_fan_have_their_own_labelled_steppers():
    temp = HTML[HTML.index('id="temp-down"'):HTML.index('id="temp-up"')]
    fan = HTML[HTML.index('id="fan-down"'):HTML.index('id="fan-up"')]
    assert "#i-thermo" in temp and "Temperature" in temp and "#i-fan" not in temp
    assert "#i-fan" in fan and "Fan speed" in fan
    step = JS[JS.index("function stepFan"):JS.index("function modeCommands")]
    assert "sendCommand" not in step


def test_climate_tiles_are_buttons_only_with_a_command():
    for tile in ("mt-recirc", "mt-auto", "mt-sterile"):
        assert re.search(r'<button type="button" disabled id="' + tile + '"', HTML)
    for tile in ("mt-front", "mt-rear", "mt-cool"):
        assert f'<div id="{tile}"' in HTML
    tiles = JS[JS.index("function renderModeTiles"):JS.index("function pressModeTile")]
    assert "$(id).disabled = !c;" in tiles
    # Sterilise lives in its tile only, not also under More climate controls.
    more = JS[JS.index("function renderClimateMore"):JS.index("function renderChargeControls")]
    assert "sterilisation" not in more


def test_schedule_repeat_shortcuts_match_the_cars_weekday_bits():
    # Mon=1 ... Sun=64: every other day is Mon, Wed, Fri, Sun.
    assert 1 + 4 + 16 + 64 == 85
    for text, mask in (("Once", 0), ("Every day", 127), ("Every other day", 85), ("Mon–Fri", 31)):
        assert f'["{text}", {mask}]' in JS
