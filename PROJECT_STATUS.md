# Project status

_Last updated: 2026-12-21_

## Phases

| Phase | State |
|---|---|
| Repository inspection & architecture assessment | DONE (docs/ARCHITECTURE.md) |
| Philippine GAC integration (vendored gac-connect 0.5.1, PH region) | DONE |
| Authentication & security (captcha, SMS, sessions, CSRF, rate limits, vault) | DONE |
| Vehicle dashboard & PWA | DONE |
| Tests & CI | DONE — 137 tests pass locally; GitHub Actions run 50467325227 succeeded (both jobs) |
| Docker build | DONE — built and smoke-tested locally and in CI |
| Separate Render service | DONE — `aion-ph-cockpit` (srv-dcj4bcbtqb8s73b8osr0), Singapore, Docker, Free, https://aion-ph-cockpit.onrender.com |
| Deployment verification | Render deploy dep-dcj4bcjtqb8s73b8ou50 **live**; startup log clean (env=production, region=PH, vault=on) |
| Real Philippine account validation | NOT STARTED — needs the owner (docs/PHILIPPINES_SETUP.md) |

## Feature verification matrix

| Feature | Implemented | Automated (mock) tests | Real PH account |
|---|---|---|---|
| +63 login, puzzle, SMS | yes | PASS | NOT TESTED |
| Vehicle discovery / selection | yes | PASS | NOT TESTED |
| Battery %, range | yes | PASS | NOT TESTED |
| Charging state / power / time to full | yes | PASS | NOT TESTED |
| Lock, doors, windows | yes | PASS | NOT TESTED |
| Location | yes | PASS | NOT TESTED |
| Climate status | yes | PASS | NOT TESTED |
| Tyre pressure | shown if reported | PASS | UNSUPPORTED on Aion UT (upstream evidence) |
| Capability discovery | yes | PASS (real Aion UT capability fixture) | NOT TESTED |
| Climate on/off/temperature/fan | yes, gated | PASS | NOT TESTED |
| Lock / unlock / windows | yes, gated | PASS | NOT TESTED |
| PWA install | yes | PASS (manifest, SW, icons; iPhone/iPad emulation) | NOT TESTED on a physical device |

## Existing production

`aion-cockpit` (srv-dciff3mk1f9s73ar0r7g, https://aion-cockpit-dlzl.onrender.com) was only read, never modified.

## Latest commit before this file

68df2984ebcf50842b0c4f63fe2b6e9f8a571143

## 2026-12-21 — v1.2.0 visual redesign

* Light (white + green) and dark (teal) themes, Auto by default; one-line panel headers; consolidated
  "Data coverage" list in Diagnostics instead of per-panel "not exposed" notes; redrawn vehicle illustration;
  5-slot mobile nav with a "More" sheet.
* New, from the car's own readings only: charging sessions observed this session, distance driven this session
  (odometer delta), battery change this session, chart metric tabs (range / battery / consumption), and a
  labelled "projected at 100 %" range.
* Not validated against a real PH vehicle yet (unchanged): see the feature matrix above.

## 2026-12-21 — v1.3.0 dense dashboard and probe terminal

- Dashboard rebuilt on the dark reference layout: hero with SOC ring, charging, range, trips, climate with mode
  tiles, TPMS sensors 1–4, vehicle access tiles, cabin air quality, battery, charging history, location,
  diagnostics with alerts, and the API terminal beside quick commands. Dark is the default theme.
- New read-only endpoints: `GET /api/vehicle/raw`, `/api/vehicle/raw/capabilities`, `/api/vehicle/alerts`.
  Sanitized server-side (`app/services/probe.py`), tests in `tests/test_probe.py`.
- Terminal commands added: `raw [accessor]`, `keys`, `find <text>`, `alerts`, `capabilities --raw`; `export`
  now includes the raw report, raw capabilities and alerts.
- Climate payload gains `recirculation` and `blowing_mode_code`; body gains `headlights_on` and
  `hazards_or_indicator_on`.
- Access tiles send lock/unlock/windows only when the capability list marks them available, through the same
  confirmation flow. The A/C button uses `climate_on` / `climate_off` the same way.

## 2026-12-22 — v1.3.1 service-worker fix

- Shell assets load network-first with versioned URLs (`?v=`), so a new release no longer pairs new HTML with an
  old cached script ("Connecting to your cockpit…" stuck).

## 2026-12-22 — v1.4.0 vehicle profiles and native-app controls (additive)

- Profiles in `app/vehicle_profiles/*.json` (AION UT PH, AION V PH Elite, AION V PH Premium), loaded and detected
  by `app/services/profiles.py`. Selector chip in the hero with Detected / Manual badge and a dialog with
  thumbnails; choice kept per opaque vehicle id on the device. Illustrations in `app/static/vehicles/`.
- Capability registry `app/services/feature_registry.py`: per feature, equipment (profile), API read (car's
  level) and API control (command catalog + car + policy) kept apart; states control_available / read_only /
  supported / unsupported / specification_unverified / unknown. `GET /api/vehicle/features?profile=`.
- Capability lists are normalized (numeric strings, whole floats) before the library parses them.
- New gated actions in `command_policy.py`: horn, flash, tailgate, sunroof, climate_manual (fan, airflow, air
  source, compressor), sterilisation, cabin ventilation, seat 1–4 ventilation level, preconditioning on/off,
  charge now, resume schedule, connector unlock. No hazard, headlight, locator or current-limit action exists.
- Status payload gains `seats`, `precondition`, `security` and `environment` (value, unit, validity, time,
  source, availability, error per sensor). PM2.5 suppressed when the car lists no sensor.
- Alerts return `state: session_expired` when GAC ends the session; the UI shows a banner with Retry and
  Sign in again and never re-authenticates by itself.
- New cards: Quick Controls, Seats, Vehicle Profile & Capabilities; expandable More climate controls, Charging
  controls, Battery preconditioning and All environment sensors. Existing layout, sidebar and terminal unchanged.
- Tests: `tests/test_multivehicle.py` plus contract tests (214 tests in total, all passing locally).

## 2026-12-22 — v1.4.1 no stale page after a release

- `/`, `/sw.js`, `/offline.html`, the manifest and unversioned `app.js` / `styles.css` are sent with
  `Cache-Control: no-cache`, so the browser checks with the server on every load.
- The script knows its release (`APP_VERSION`); if `/api/version` reports another, the page reloads once
  (`/?r=<version>` stops a loop). Seen live: an iPad kept running 1.3.x after 1.4.0 was deployed.

## 2026-12-22 — v1.4.2 one button per action, honest range

- Horn and flash only in Quick Controls (removed the duplicate Horn tile in Vehicle Access).
- One manual climate start ("Start manually") next to Apply temperature, using the fan speed picker and the
  airflow / air source / compressor choices under More climate controls; the old "Start with fan speed" is gone.
- Removed the NEDC / WLTP / DYN switch: the car reports one range figure and no standard.
- Horn confirmed on the owner's Aion UT (two horn_on commands accepted, horn sounded).

## 2026-12-22 — v1.4.3 stop buttons and command limit

- Horn and Flash lights toggle: after a start is accepted the tile sends `horn_off` / `flash_off`. The car does
  not report either state, so the tile follows the commands sent from this page and resets on reload.
- A stop may be sent while an earlier command is still being confirmed.
- The app's own limit was 10 commands per 10 minutes and refused every button after that (seen live, HTTP 429).
  It is now 60 per 10 minutes; the library's budget towards GAC (6 a minute, 60 an hour) is unchanged.
- Sent, refused and failed commands also show in the toast, visible from any scroll position.
- Command answers are checked automatically: accepted / succeeded / failed with GAC's result code is printed in the
  terminal panel and written to the server log (`command <name> result: ...`; no VIN or account data).
- Button activity: sending / waiting (moving bar), confirmed by the vehicle (green), refused (red shake), and a pulse
  on Horn / Flash while started. "Confirmed" appears only on the vehicle's own success answer.

## 2026-12-22 — v1.4.4 separate temperature and fan steppers

- The temperature − / + had a fan icon between them. It is now labelled Temperature, and fan speed has its own
  − / + (within the speeds the car lists) in place of the drop-down. Values are sent only by the buttons below.

## 2026-12-22 — v1.4.5 climate tiles are buttons

- Recirculate (fresh air / recirculate, only while the A/C runs), Auto and Sterilise can be pressed, each through the
  normal confirmation. Sterilise moved out of More climate controls. Defog and Max Cool have no command.
- Confirmed by the owner's car in the server log: horn_off, flash_on/off, climate_on/off, charge_now (code 0).

## 2026-12-22 — v1.5.0 charging schedule and missing displays

- Charging: set start, stop (or the car's charge limit) and repeat days, or one time only. Confirmed, validated on the
  server and sent with the library's `set_charge_window`. The saved times shown are the ones the car reports.
- Vehicle Access: hood, car power, and which door or window is open. Trips: departure plans, read when asked, view only.
- Simulated replies only: neither the schedule nor the departure plans have been tried on the owner's car.
