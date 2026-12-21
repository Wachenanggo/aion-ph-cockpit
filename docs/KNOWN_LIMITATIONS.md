# Known limitations

1. **Not validated on a real Philippine account or car.** All automated tests use mocks. Upstream lists PH as an
   available market but has confirmed only AU and NZ. Treat every vehicle feature as unverified until
   `docs/PHILIPPINES_SETUP.md` steps are recorded as PASS.
2. **One GAC session per account.** Signing in here can sign the official app out, and vice versa. The library
   rotates the account token after sign-in, which upstream found keeps the vehicle session alive after a later
   official-app sign-in, but this is not guaranteed.
3. **Unofficial protocol.** GAC can change endpoints, encryption, key material or client-version checks at any time.
   If GAC refuses SMS for an "outdated" client, set `GAC_APP_VERSION`.
4. **Shared request budget.** The library allows ~20 GAC requests per minute per server process for all users
   combined. Run one deployment per owner; do not host many users on one instance.
5. **In-memory sessions.** A restart clears them (Render free plan restarts often). `ENCRYPTION_KEY` mitigates by
   restoring from an encrypted cookie; if the server restarts mid-refresh, the cookie may hold a spent refresh token
   and a new sign-in is needed.
6. **Single process.** Run exactly one uvicorn worker; multiple workers or instances would not share sessions.
7. **Capability-gated commands.** If GAC does not return the vehicle capability list, all remote buttons stay hidden
   (by design). Commands are "accepted" by GAC before the car acts; the app polls for the car's result for up to
   ~90 s, then reports "unknown" and asks you to refresh.
8. **Not exposed:** horn, light flash, tailgate, sunroof, fridge, seat ventilation, charge scheduling/charge-now,
   battery preconditioning, sterilisation, PIN-gated power commands, push notifications, trip history.
   The Vehicle Access tiles show tailgate, sunroof and lights as status only; Horn & Flash stays disabled.
9. **Tyre pressure:** the Aion UT does not report it; shown as "Not supported".
10. **A/C state fields** depend on what the car reports; on some reports they show "Unavailable".
11. **Location** is shown as coordinates with links to Google/Apple Maps; no embedded map (keeps CSP strict and
    data private).
12. **iOS PWA** cannot receive background updates; the dashboard refreshes only while open (every 2 minutes,
    plus on return to the app).
13. **Charts and charging history cover this session only.** GAC exposes no reading history or charge log, so the
    Range & efficiency chart and the "Charging history" table are built from the live readings this cockpit took
    while you were signed in (kept in server memory, max 120 readings, cleared on sign-out, vehicle switch or
    restart). Charging sessions show start/end SOC and peak power as the car reported them; energy delivered and
    AC/DC type are never filled in because GAC does not report them.
14. **Range standard (NEDC / WLTP / DYN)** is a display label only. GAC does not say which standard the car's range
    follows, and choosing one does not change any figure. "Projected at 100 %" is the car's own range divided by
    its SOC (shown only at 10 % SOC or more) and is labelled as an estimate.
15. **Appearance** is dark by default (the reference design); Auto and Light (white and green) are in Settings. That choice
    is the only thing stored in the browser (`localStorage` key `aion-ph-theme`).
16. **Probe terminal.** `raw`, `keys`, `find <text>` and `capabilities --raw` show the car's whole last report and
    its own capability list, sanitized on the server (VIN, plate, phone, names, tokens, IDs, coordinates and
    addresses are redacted; depth and size are bounded). Use it to look for fields the dashboard does not decode
    yet (for example trip A/B). The terminal only reads: it makes fixed GET requests, takes one checked argument,
    and can never send a vehicle command.
17. **Alerts** come from GAC's vehicle alarm page, read at most every five minutes. If GAC refuses that page, the
    Alerts tile says "Not available" and you stay signed in. Service schedule is still not exposed.
18. **Recirculation** is decoded from the car's `cyclingMode` (1 = recirculate, 2 = fresh air), observed on the
    Aion UT. Other codes show as not reported. Front/rear defog and Max Cool are not in the report and stay greyed.
19. **Cabin air quality** shows PM2.5 only when the car reports it; the bands (0–12 good … >150 very poor) are the
    common PM2.5 scale, not a GAC figure.
