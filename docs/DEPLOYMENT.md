# Deployment (Render, separate service)

**Do not** modify the existing `aion-cockpit` service (`https://aion-cockpit-dlzl.onrender.com/`), its environment,
branch or settings. This app is a new service from a different repository.

## Option A — Blueprint (recommended)

1. Render dashboard → **New → Blueprint** → connect `Wachenanggo/aion-ph-cockpit`, branch `main`.
2. Render reads `render.yaml` and proposes one web service, `aion-ph-cockpit` (Docker, Singapore, Free,
   health check `/healthz`). `SESSION_SECRET` is generated automatically.
3. Fill the `sync: false` variables when prompted:
   * `ALLOWED_PHONES` — your own number(s), e.g. `+639171234567` (strongly recommended).
   * `ENCRYPTION_KEY` — optional; generate with
     `python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`.
4. **Apply**. Wait for "Deploy live", then open `https://aion-ph-cockpit-XXXX.onrender.com/healthz` → `{"status":"ok"}`.

## Option B — manual web service

New → Web Service → repo `Wachenanggo/aion-ph-cockpit` → Runtime **Docker**, Region **Singapore**, Plan **Free**,
Branch `main`, Health check path `/healthz`, and the same environment variables as above plus `APP_ENV=production`.

## Wait for CI before deploying

In the service's settings set **Auto-Deploy → After CI checks pass** (Render's "wait for checks" option), so a commit
deploys only after the GitHub Actions workflow succeeds.

## Verify a deployment

```bash
URL=https://aion-ph-cockpit-XXXX.onrender.com
curl -fsS $URL/healthz
curl -fsS $URL/readyz
curl -fsS $URL/manifest.webmanifest
curl -sI $URL/api/session | grep -i -E 'set-cookie|content-security-policy'
```

## Free plan limitations

* The instance sleeps after ~15 minutes without traffic; the first request then takes ~30–60 s.
* Each restart or redeploy clears in-memory sessions. With `ENCRYPTION_KEY` set, signed-in browsers are restored
  from their encrypted cookie; without it, sign in again (puzzle + SMS).
* No persistent disk: the library's request-budget record is reset on restart (it is conservative within a run).
* Always-on availability is **not** guaranteed on the free plan.

## Rollback

Render → service → **Events** → choose an earlier successful deploy → **Rollback**. Or revert the commit on `main`.
