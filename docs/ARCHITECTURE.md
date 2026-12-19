# Architecture

## Repository assessment (initial inspection, 2026-12-19)

| Repository | Content | Usable source? |
|---|---|---|
| `Wachenanggo/aion-ph-cockpit` | Empty (no commits) | — |
| `Wachenanggo/aion-UT-cockpit-pwa--For-PH` | Fork of the Thai release; identical file set: `run.pyc`, `src/dashboard.pyc`, `src/gac_connect/*.pyc`, static images, Dockerfile, render.yaml, PDFs | **No** — compiled bytecode only, no PH changes |
| `VRmagician/aion-cockpit-pwa-releases` | Thai production release, compiled `.pyc` + assets | **No** — not editable; not used |
| `leecaochang/ha-gac-connect` | Home Assistant integration with a vendored `gac-connect` 0.5.1 library (full Python source, checksummed provenance) | **Yes** — basis of this app |
| `wattferry/ha-gac-connect` | Upstream lineage | Reference |

No prototype ZIP was available in this environment. Decision: build a clean implementation, vendoring the
protocol library **unmodified** and writing the web app around it.

## Philippine support in the library

`const.py`: `"PH": ("sg", "sea", "+63", "Asia/Manila")` →

* main API: `sg-app-api.gac-international.com` (account, captcha, SMS, sign-in, vehicle list)
* IoV gateway: `sea-public-iov-sdk-access.gac-international.com` (status, capabilities, commands)
* calling code `+63`, time zone `Asia/Manila`, profile `intl` (shared key material), listed in GAC's picker,
  **not** in the library's confirmed regions.

The same backend pair serves Thailand (+66), which is how the Thai AION Cockpit works; PH differs only by calling
code, `region` header and time zone. Nothing was hand-edited: no `+66 → +63` substitution, no invented endpoint.

## Components

```
app/
  main.py               app factory, middleware (sessions, vault cookie, security headers, logging), static routes
  config.py             validated environment configuration
  errors.py             AppError + safe mapping from library exceptions
  logging_setup.py      JSON logs with secret redaction
  api/
    deps.py             session lookup, CSRF + origin checks, client IP, rate-limit helper
    auth.py             /api/session, /api/auth/{start,puzzle,puzzle/new,verify,cancel,logout}
    vehicles.py         /api/vehicles, /api/vehicles/select, /api/vehicle/{status,capabilities,commands}, diagnostics, reconnect
    system.py           /healthz, /readyz, /api/version
  services/
    gac_service.py      per-session orchestration of the vendored GacClient
    command_policy.py   allowed actions, capability gating, parameter validation, dispatch
    vehicle_view.py     VehicleStatus → dashboard JSON (nulls, support flags, masking)
  security/
    sessions.py         AppSession, SessionManager (idle/absolute expiry, cap), Vault (Fernet cookie)
    rate_limit.py       sliding-window limits
  static/               index.html, app.js, styles.css, sw.js, manifest, offline page, icons
  _vendor/gac_connect/  gac-connect 0.5.1, unmodified (provenance.json checksums verified by tests)
```

## Request flow

1. `GET /api/session` creates (or finds) a server-side session; the browser receives `aion_sid` (HttpOnly, Secure,
   SameSite=Strict) and a CSRF token in JSON, kept in JS memory only.
2. `POST /api/auth/start` (CSRF) validates region and a PH mobile number, enforces the optional allowlist and rate
   limits, creates a dedicated `GacClient("PH")` for this session and fetches the puzzle.
3. `POST /api/auth/puzzle` → `request_sms`: a wrong slide returns a fresh puzzle; a right one sends the SMS.
4. `POST /api/auth/verify` → `login_sms` (main token → SSO ticket → IoV session → account-token rotation), then the
   vehicle list. A single vehicle is auto-selected; its capability list is read (read-only).
5. `GET /api/vehicle/status` reads status at most once per 30 s (else returns the cached copy, labelled).
6. `POST /api/vehicle/commands` (CSRF, capability gate, confirmation gate, validation, one-at-a-time lock) sends
   exactly once; never retried. `GET /api/vehicle/commands/{id}` polls GAC for the car's result.

## Rate limiting layers

* Library (process-wide): one request at a time, ≥1 s apart, 20/min, 240/h, 3000/day; commands 6/min, 60/h;
  full stop during a GAC 429 cool-down. State in `GAC_CONNECT_LIMITS` file.
* App: sign-in start 10/15 min per IP and 5/h per phone; puzzle 15/15 min per session; code entry 20/h per IP and
  5 tries per SMS; API 120/min per session; commands 10/10 min per session.

## Persistence

In-memory sessions (single process, one uvicorn worker). Optional `ENCRYPTION_KEY` adds an encrypted cookie
(`aion_vault`) holding the GAC token pair, region and vehicle list, used only to rebuild a session after a restart.
It is rewritten whenever the single-use refresh token rotates. Parallel requests after a restart share one restored
session so a refresh token is never spent twice. No database is used.

## Deviations from upstream behaviour

* No push channel (MQTT); command results are polled via the library's `poll_command_result`.
* Commands offered are a subset (climate, locks, windows); horn, lights, tailgate, sunroof, fridge, charging
  schedule, PIN-gated power commands are not exposed.
* Remote actions require the car's capability list (or a confirmed result), which is stricter than the HA
  integration's user-override model.
* The library's request-limit file lives in `/app/data` (container) instead of the user cache folder.
