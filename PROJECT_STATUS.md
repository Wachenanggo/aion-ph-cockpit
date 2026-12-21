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
