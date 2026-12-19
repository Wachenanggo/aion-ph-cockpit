# Testing

## Run everything

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest -q
bandit -q -c pyproject.toml -r app
pip-audit -r requirements.txt
```

## Suites

| File | Covers |
|---|---|
| `tests/test_region_phone.py` | PH region hosts/calling code/time zone, +63 normalization variants, rejection of landlines and foreign numbers |
| `tests/test_protocol_ph.py` | Real vendored `GacClient("PH")` against `FakeGacServer`, which decrypts each request with the library's key material: captcha host/headers, SMS payload (`+63`, `9171234567`), sign-in chain, request signatures (HMAC verified per profile), vehicle list, status decoding, capability read, lock and climate command bodies, HTTP 429 cool-down, local command budget |
| `tests/test_api_flow.py` | App flows with `FakeClient`: sign-in, wrong puzzle, code lockout, status live/cached, nulls not invented, stale fallback, expired session, GAC rate limit, capability gating, command results, confirmations, parameter validation, no commands during reads |
| `tests/test_security.py` | Unauthenticated access, CSRF, origin, per-session tokens, cross-user isolation, forged cookies, cookie flags, headers, docs disabled, error echo, rate limits, allowlist, redaction, configuration validation |
| `tests/test_sessions_vault.py` | Idle/absolute expiry, session cap, vault round-trip/tamper/expiry/other key, restart restore, logout |
| `tests/test_app_shell.py` | `/healthz`, `/readyz`, static files, manifest validity, icon sizes, service-worker API exclusion, iOS meta, no inline scripts, vendored-library checksums |
| `tests/test_integration_full.py` | Whole stack: app + real client + fake GAC, from phone entry to a confirmed lock result |

## Last recorded run (2026-12-19, Python 3.13 locally)

* `pytest`: **137 passed**
* `ruff check .`: all checks passed
* `bandit`: no issues
* `pip-audit`: no known vulnerabilities
* Docker image built (with the sandbox's proxy CA added only for the local build); container healthy, `/healthz`,
  `/readyz`, `/`, manifest and service worker served; runs as uid 10001; graceful shutdown logged; no errors in logs.
* Browser check (Playwright Chromium, iPhone 13 and iPad Pro 11 emulation, fake GAC client): full sign-in to
  dashboard, 0 JavaScript errors, no browser storage used, cookie not readable from JS, service worker registered,
  Unlock opened the confirmation dialog and Cancel sent nothing.

## What the tests do not prove

They do **not** prove that GAC's real servers accept Philippine accounts, that the SMS arrives, or that an AION UT
sold in the Philippines reports the same fields. That requires the manual procedure in
[PHILIPPINES_SETUP.md](PHILIPPINES_SETUP.md). CI never uses real credentials.
