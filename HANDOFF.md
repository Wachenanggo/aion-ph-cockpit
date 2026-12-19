# Handoff

Read PROJECT_STATUS.md first. Everything automatable is done; what remains needs the owner.

## Where things are

* App code: `app/` (entry `app/main.py:create_app`, service logic `app/services/gac_service.py`,
  command safety `app/services/command_policy.py`, sessions/vault `app/security/sessions.py`).
* Protocol library: `app/_vendor/gac_connect/` — vendored unmodified; `tests/test_app_shell.py::test_vendored_library_unmodified`
  enforces the checksums in `app/_vendor/provenance.json`. To upgrade, replace the folder and provenance from
  https://github.com/leecaochang/ha-gac-connect (`custom_components/gac_connect/_vendor/`), then run the tests.
* Frontend: `app/static/` (no build step).
* Tests: `tests/` (`conftest.py` has `FakeGacServer` — protocol-level fake — and `FakeClient`).
* Deploy: `Dockerfile`, `render.yaml`, docs in `docs/DEPLOYMENT.md`.

## Verify state

```bash
git log --oneline -1
pip install -r requirements-dev.txt
ruff check . && python -m pytest -q        # last result: 137 passed
```

Render service: `aion-ph-cockpit`, id `srv-dcj4bcbtqb8s73b8osr0`, workspace `tea-dcife34ipgvc738u711g`,
URL https://aion-ph-cockpit.onrender.com. Env vars set: APP_ENV, SESSION_SECRET, ENCRYPTION_KEY, GAC_REGION,
GAC_ALLOWED_REGIONS, COOKIE_SECURE, TRUSTED_PROXY_HOPS, LOG_LEVEL. **ALLOWED_PHONES is not set yet** (owner's number).

## Remaining actions (owner)

1. In Render → aion-ph-cockpit → Environment, add `ALLOWED_PHONES=+63XXXXXXXXXX` (your number). Strongly recommended.
2. Optional: Settings → Auto-Deploy → "After CI checks pass".
3. Run the manual validation in `docs/PHILIPPINES_SETUP.md` on your phone; record PASS/FAIL in PROJECT_STATUS.md.
4. If SMS is refused: set `GAC_APP_VERSION` to the official app's current version and redeploy.

## Notes for a future session

* The sandbox needs the proxy CA for local `docker build` (see docs/TESTING.md); the committed Dockerfile needs nothing special on Render/CI.
* Never ask the owner for SMS codes, tokens or cookies. Never send a vehicle command without their explicit request.
