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
14. **One range figure.** The car sends a single range value (`remainVoyageCourse`), the same estimate its own
    screen shows, and does not say which standard it follows. The NEDC / WLTP / DYN switch was removed in 1.4.2
    because it could never change the number. "Projected at 100 %" is the car's own range divided by its SOC
    (shown only at 10 % SOC or more) and is labelled as an estimate.
15. **Appearance** is dark by default (the reference design); Auto and Light (white and green) are in Settings. The
    browser stores two preferences only: the theme (`localStorage` key `aion-ph-theme`) and the chosen vehicle
    profile per opaque vehicle id (`aion-ph-vehicle-profile`). Never the VIN, the session or the car's data.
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
20. **Vehicle profiles (AION UT PH, AION V PH Elite, AION V PH Premium).** GAC returns the model name but not the
    trim, so an AION UT is detected automatically while an AION V needs a manual Elite/Premium choice ("Vehicle
    identification requires manual selection."). The profile changes only the picture and the equipment list;
    remote controls always follow the car's own capability list. The AION V equipment comes from public Philippine
    listings (GAC Philippines, Zigwheels PH) and is partly unverified: ventilated front seats and the panoramic
    sunroof are listed for both trims, massage seats for the Premium only; heated seats, battery-to-trim mapping
    (sources disagree), PM2.5 and several others are marked "Specification verification required". The car
    pictures are illustrations drawn for this cockpit, not GAC photographs.
21. **No API command, so no button:** hazard lights, headlights (read only from the status report), the vehicle
    locator (listed by the car but the API has no command), seat heating, massage, air purifier, defrost and a
    charging-current limit. The car lists charging current and voltage as read-only (capability level 1), so the
    cockpit shows "Current limit: Not available" instead of an 8 A setting that would do nothing.
22. **New gated controls** (each only when the car lists it, each through the same confirmation and result polling):
    horn, flash lights, tailgate, sunroof, manual climate with airflow outlet, air source and compressor (fan
    only), cabin sterilisation, cabin ventilation, seat ventilation levels per seat, battery preconditioning start
    and cancel, charge now, resume schedule, and charging connector unlock. Battery preconditioning modes 2 and 3
    (scheduled) are listed as the car reports them but are not sent.
23. **Capability numbers sent as text or decimals** (`"7"`, `7.0`) are turned into whole numbers before parsing, so
    the fan speeds, airflow and seat levels are no longer dropped. This is the likely cause of manual climate
    showing as unsupported on the live car; confirm it on the car after this release.
24. **PM2.5** is hidden when the car lists no PM2.5 sensor, even if its report holds `0`: the environment panel shows
    "Sensor unavailable on this vehicle/API profile." instead of "Good". Humidity and CO₂ are not in the report.
25. **Ended GAC session on alerts.** When GAC ends the account session (usually because the official app signed in),
    the Alerts tile says "Session ended", no older list is kept, and a banner offers Retry and Sign in again. The
    cockpit never signs in again by itself.
