# Security

## Threat model

A single owner (or a few trusted people) runs a public HTTPS deployment that holds live GAC sessions able to
unlock a car. Main risks: someone else using the server, cross-site requests, token leakage via logs or the browser,
SMS abuse, accidental physical actions.

## Controls

| Risk | Control | Test |
|---|---|---|
| Credential exposure in the browser | Tokens never leave the server. Browser has an opaque random id in an **HttpOnly, Secure, SameSite=Strict** cookie. No localStorage/sessionStorage/IndexedDB use. | `test_cookie_flags`, `test_frontend_never_stores_credentials` |
| Cross-site request forgery | Per-session CSRF token (header `X-CSRF-Token`, constant-time compare) + `Origin`/`Referer` same-origin check on every POST; SameSite=Strict. | `test_csrf_required_on_state_changes`, `test_cross_origin_refused_even_with_token`, `test_csrf_token_is_per_session` |
| Cross-user access | One `GacClient` per browser session; vehicle ids are HMACs of the VIN with the server secret; foreign ids answer 404 exactly like unknown ones; full VIN never sent to the browser. | `test_session_isolation_between_users`, `test_forged_session_cookie_ignored` |
| Unauthenticated access | Every vehicle endpoint requires a signed-in session (401). | `test_unauthenticated_*` |
| Brute force / SMS abuse | Rate limits per IP, per phone, per session; 5 code attempts per SMS; optional `ALLOWED_PHONES` allowlist checked **before** contacting GAC; GAC budgets enforced locally. | `test_auth_start_rate_limited_*`, `test_wrong_code_then_lockout`, `test_phone_allowlist` |
| Accidental physical action | No command at startup, sign-in, refresh or background sync; capability gate; server-enforced confirmation for unlock, window open, A/C start; parameter validation against the car's ranges; one command at a time; never auto-retried. | `test_no_command_sent_during_login_or_reads`, `test_consequential_command_requires_confirmation`, `test_climate_parameters_validated` |
| Secret leakage in logs | JSON logs pass a redactor (tokens, JWTs, phones, VINs, codes, long secrets); tracebacks are reduced to the exception type; the library's DEBUG excerpts are suppressed. | `test_redaction`, `test_log_formatter_redacts_and_drops_tracebacks` |
| Error leakage | Fixed messages per failure class; validation errors list field names only. | `test_validation_errors_do_not_echo_input` |
| XSS / clickjacking | Strict CSP (`script-src 'self'`, no inline scripts), `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: no-referrer`, HSTS. All dynamic text is escaped in `app.js`. | `test_security_headers`, `test_index_has_ios_pwa_meta_and_no_inline_script` |
| Caching of private data | `/api/*` is `Cache-Control: no-store`; the service worker never intercepts `/api/*`. | `test_service_worker_never_caches_api` |
| Session lifetime | Idle 12 h, absolute 7 days after sign-in (configurable); logout deletes server session and both cookies. | `test_idle_expiry`, `test_absolute_expiry_after_sign_in`, `test_logout_*` |
| Persisted credentials | Only with `ENCRYPTION_KEY`: Fernet (AES-128-CBC + HMAC-SHA256) cookie, TTL = absolute session age, tamper/other-key rejected. | `test_vault_*`, `test_restart_restores_session_from_vault` |
| Weak configuration | Production refuses to start without a ≥32-char `SESSION_SECRET`; all env values validated. | `test_production_requires_session_secret`, `test_invalid_config_rejected` |
| Dependencies | `pip-audit` and `bandit` in CI; bounded versions. | CI |

## Operator guidance

* Set `ALLOWED_PHONES` to your own number(s) on any public URL.
* Keep `SESSION_SECRET` and `ENCRYPTION_KEY` only in Render's environment settings. Rotating either signs everyone out.
* Never share SMS codes, cookies or tokens with anyone, including AI assistants or issue trackers.
* The vendored key-material files are the public client keys published by upstream; they are not secrets of yours.

## Reporting

Open a GitHub issue **without** any personal data, or contact the repository owner privately.
