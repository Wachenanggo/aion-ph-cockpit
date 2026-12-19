# Philippines setup and real-account validation

## What "PH" means here

| Setting | Value | Source |
|---|---|---|
| Region code / `region` header | `PH` | gac-connect `const.py` |
| Calling code | `+63` (`countryTelCode`) | gac-connect `const.py` |
| Mobile sent to GAC | national number without leading 0, e.g. `9171234567` | gac-connect `phone.py` + app check (10 digits starting with 9) |
| Main API host | `sg-app-api.gac-international.com` | gac-connect |
| IoV gateway host | `sea-public-iov-sdk-access.gac-international.com` | gac-connect |
| Time zone header | `Asia/Manila` | gac-connect |
| Key profile | GAC International (`intl`) | gac-connect |
| Upstream status | listed in GAC's picker, **not confirmed** with a real car | gac-connect `CONFIRMED_REGIONS = {AU, NZ}` |

Accepted inputs: `09171234567`, `9171234567`, `+639171234567`, `00639171234567`, with spaces, dashes or brackets.
Landlines and non-PH prefixes are refused before anything is sent.

## Safe manual validation procedure

Do this yourself, in the deployed app, on your own phone. **Do not share your number, SMS code, cookies or
tokens with anyone (including chat assistants).** Read-only steps first; commands only with your explicit
decision, while you are near the car.

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Open the deployed app URL in Safari | Start screen with the one-session warning | NOT TESTED |
| 2 | Region "Philippines (+63)" is preselected | — | NOT TESTED |
| 3 | Enter your own +63 number, tick the acknowledgement, Continue | Puzzle appears | NOT TESTED |
| 4 | Solve the puzzle | "A verification code was sent by SMS" | NOT TESTED |
| 5 | SMS arrives on your phone | — | NOT TESTED |
| 6 | Enter the code in the app | Signed in | NOT TESTED |
| 7 | Vehicle list | Your AION UT appears (masked VIN) | NOT TESTED |
| 8 | Dashboard loads read-only status | Values shown, "Live" label | NOT TESTED |
| 9 | Compare SOC % and range with the official GAC app | Match (allow GAC update lag) | NOT TESTED |
| 10 | Charging state and lock state | Match the car | NOT TESTED |
| 11 | Connection panel: "Capability list: Read from vehicle" | Remote buttons listed | NOT TESTED |
| 12 | (Optional, explicit consent) Start A/C at 24 °C for 10 min, then Stop A/C | Confirmation dialog, then "confirmed by the vehicle" | NOT TESTED |

Record each as **PASS / FAIL / NOT TESTED / UNSUPPORTED** in `PROJECT_STATUS.md`. If a step fails, note the
on-screen message and the GAC result code (shown for command rejections), never the code or tokens.

## If sign-in fails

* "GAC refused to send a code": the number may not be registered in the PH GAC app, or GAC rejects the client
  version. Try `GAC_APP_VERSION` = the version shown in the official app's About screen, redeploy, retry later.
* Region mismatch suspicion: a PH account might in principle live on another backend. Upstream lists PH on the
  Singapore pair; if sign-in consistently fails with a valid number, report it upstream (without personal data).
