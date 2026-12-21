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
