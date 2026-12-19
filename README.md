# AION PH Cockpit

An **unofficial**, Philippine-oriented web cockpit (installable PWA) for GAC AION vehicles, built for the
**AION UT** on a **Philippine GAC account (+63)**. It runs as your own small server (for example on Render,
Singapore region) and works in Safari on iPhone and iPad, Chrome on Android, and desktop browsers.

> Not affiliated with, endorsed by, or supported by GAC. It speaks GAC's private mobile-app protocol through the
> MIT-licensed [`gac-connect`](https://github.com/leecaochang/gac-connect) library. GAC can change that protocol at
> any time. Use it only with your own account and vehicle.

> ⚠️ **One session per account.** GAC allows one active app session. Signing in here **may sign the official GAC
> app out** on your phone, and signing in again in the official app may end this one. The app says so before you
> sign in.

## Status at a glance

| Area | State |
|---|---|
| PH region config (+63, `sg-app-api`, `sea-public-iov-sdk-access`, Asia/Manila) | Implemented, tested against a protocol-level mock |
| Puzzle CAPTCHA → SMS → sign-in | Implemented, mock-tested |
| Vehicle discovery and selection | Implemented, mock-tested |
| Battery, range, charging, doors, locks, windows, location, climate status | Implemented, mock-tested |
| Capability discovery (vehicle's own capability list) | Implemented, tested with a real Aion UT capability response |
| Remote climate, lock/unlock, windows | Implemented behind capability checks and confirmations |
| **Real Philippine account / real car** | **NOT TESTED** — see [docs/PHILIPPINES_SETUP.md](docs/PHILIPPINES_SETUP.md) |

Upstream `gac-connect` lists the Philippines in GAC's own country picker but has **not** confirmed it with a real
car (only AU and NZ are confirmed; an Aion UT on the Thai/Singapore gateway informed many details). Treat every
vehicle feature as unverified for PH until the manual validation in `docs/PHILIPPINES_SETUP.md` is recorded.

## Features

* Sign in with a Philippine mobile number (`0917…`, `917…` or `+63 917…`), GAC's slide puzzle and SMS code.
* Dashboard: battery %, estimated range, charging state, power/current/voltage, time to full, charge window,
  12 V battery, odometer, lock state, each door and window, tailgate, bonnet, location (with map links),
  cabin/outside temperature, A/C state. Missing values show **Unavailable**; features the car lacks show
  **Not supported**. Live vs cached data is labelled with read time and the car's own report time.
* Remote actions (only when the car's capability list allows them): A/C start (Auto), stop, temperature,
  A/C with fan speed, lock, unlock, close/open windows. Unlock, window opening and A/C start require a
  confirmation dialog, enforced by the server too.
* Command results are polled from GAC's gateway and shown (succeeded / failed with the car's reason).
* Connection panel: session state, last success, last error, capability source, manual reconnect.
* PWA: manifest, icons, service worker (caches the app shell only, never `/api`), offline page.

## Architecture (short)

```
Browser (PWA)  ──HTTPS, HttpOnly cookie + CSRF──►  FastAPI app (this repo)  ──encrypted+signed──►  GAC PH backends
  no credentials stored                          per-user server-side session         sg-app-api.gac-international.com
                                                 vendored gac-connect client          sea-public-iov-sdk-access.gac-international.com
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start (local)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # COOKIE_SECURE=false for plain http
set -a; . ./.env; set +a
uvicorn app.main:get_app --factory --reload --port 8000
# open http://localhost:8000
```

### Docker

```bash
docker build -t aion-ph-cockpit .
docker run --rm -p 10000:10000 -e SESSION_SECRET="$(python -c 'import secrets;print(secrets.token_urlsafe(48))')" aion-ph-cockpit
# http://localhost:10000 (cookies are Secure: use HTTPS, or add -e COOKIE_SECURE=false for local http)
```

## Deploy to Render (separate service)

This repository deploys as a **new** Render web service named `aion-ph-cockpit` (Docker, Singapore, free plan) via
[`render.yaml`](render.yaml). It never touches the existing `aion-cockpit` service. Full steps, including the
environment variables to set, are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `SESSION_SECRET` | yes (production) | ≥32 random chars; keys opaque vehicle ids. Render generates it. |
| `ENCRYPTION_KEY` | no | Fernet key. Enables the encrypted "stay signed in" cookie that survives restarts. |
| `ALLOWED_PHONES` | no, **recommended** | Comma-separated E.164 numbers allowed to sign in (e.g. `+639171234567`). Stops strangers using your server to trigger GAC SMS. |
| `GAC_REGION` / `GAC_ALLOWED_REGIONS` | no | Default `PH`. |
| `COOKIE_SECURE` | no | Default `true`. Set `false` only for local plain-http. |
| `SESSION_IDLE_MINUTES` / `SESSION_ABSOLUTE_HOURS` | no | Default 720 / 168. |
| `TRUSTED_PROXY_HOPS` | no | Default 1 (Render's proxy). Used for per-IP rate limits. |
| `STATUS_MIN_INTERVAL` | no | Minimum seconds between live status reads (≥30). |
| `LOG_LEVEL` | no | `INFO` by default. |
| `GAC_APP_VERSION` | no | Override the app version GAC sees (library default 2.0.35) if GAC refuses SMS for "old" clients. |

## Install on iPhone / iPad

Open your Render URL in **Safari** → **Share** → **Add to Home Screen**. Launch it from the icon for a full-screen
app. Android: Chrome menu → **Install app**.

## Testing

```bash
ruff check . && python -m pytest -q && bandit -q -c pyproject.toml -r app && pip-audit -r requirements.txt
```

137 automated tests: phone/region, protocol-level PH sign-in and reads with the real vendored client against a fake
GAC that decrypts and verifies each request, API flows, security (CSRF, origin, isolation, cookies, headers,
redaction, rate limits, config), vault persistence, PWA/static checks. Mocks prove wiring, **not** real GAC
compatibility. See [docs/TESTING.md](docs/TESTING.md).

## Security

Credentials and GAC tokens stay on the server; the browser holds only an opaque HttpOnly, Secure, SameSite=Strict
session cookie. CSRF tokens + origin checks on every state-changing request, strict CSP, rate limits on sign-in and
commands, secret redaction in logs. See [docs/SECURITY.md](docs/SECURITY.md).

**Never** paste your SMS code, tokens or cookies into chat, GitHub issues or support requests.

## Known limitations

See [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md). Highlights: unverified on a real PH account; one GAC
session per account; Render free plan sleeps after inactivity and loses in-memory sessions on restart (set
`ENCRYPTION_KEY` to survive restarts); GAC's request budget (~20 requests/minute per server) is shared by all users
of one deployment — run one deployment per owner.

## Troubleshooting

| Symptom | What to do |
|---|---|
| "GAC refused to send a code" | Check the number is the one registered in the PH GAC app. Wait and retry. If it persists, GAC may require a newer client version: set `GAC_APP_VERSION` to the current official app version. |
| Puzzle keeps failing | Line the piece's left edge up with the gap; each wrong try fetches a new puzzle. |
| "GAC asked us to slow down" | Wait the shown seconds. The server stops sending entirely during GAC's cool-down. |
| Official app got signed out | Expected (one session per account). Signing in there may sign this app out in turn. |
| Signed out after a while on Render | The free instance restarted. Set `ENCRYPTION_KEY` so sessions survive restarts. |
| Remote buttons missing | The car's capability list did not confirm that control; see the Connection panel. |

## Upgrade and rollback

Upgrade: push to `main` (Render auto-deploys after CI passes if you enable "wait for CI"), or **Manual Deploy →
Deploy latest commit**. Rollback: Render dashboard → **Events** → pick the previous successful deploy → **Rollback**,
or `git revert` and push. Sessions are in memory, so users sign in again after a deploy unless `ENCRYPTION_KEY` is set.

## Credits and license

MIT — see [LICENSE](LICENSE) and [NOTICE](NOTICE). GAC protocol support by the MIT-licensed `gac-connect`
(GAC Connect contributors; upstream wattferry), vendored unmodified with checksums.
