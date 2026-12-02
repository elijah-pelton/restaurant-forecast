# Adding the app to a website

The app in `app/` is static: HTML, CSS and JavaScript. Build it with `python tools/build_app.py dist/forecast` and serve that folder
from any static host. Everything optional is set in `config.js`; the host site can replace that file without touching the app.

| Setting | What it does | Empty means |
|---|---|---|
| `sourceUrl` | footer link to the source code (the AGPL licence asks for one on a hosted copy) | no link |
| `consultUrl` | "Book a call" link on the last screen | the link is hidden |
| `sendUrl` | endpoint for "send my results" | Send copies the summary and opens `consultUrl` |
| `turnstileSiteKey` | Cloudflare Turnstile widget on the send form | no widget |
| `weatherProxy` | the saved-weather service (`weather-cache/`) | the browser asks Open-Meteo directly |
| `notifyUrl` | endpoint for "email me when my area's weather is ready" | the email box is hidden |
| `backtestDays`, `backtestStep` | length of the honesty test | 182 days, a start every 4 days |

## Send endpoint (`sendUrl`)

The browser POSTs JSON only when the visitor presses Send:

```json
{
  "name": "string, up to 100",
  "email": "string, up to 200",
  "note": "string, up to 2000",
  "lang": "en | es",
  "summary": "plain-text results summary, or empty if the visitor unticked it",
  "forecastCsv": "the forecast CSV, or empty unless the visitor ticked it",
  "website": "honeypot: must be empty",
  "turnstileToken": "Turnstile token, when a site key is set"
}
```

The raw sales file is never sent. The endpoint should:

1. Refuse when `website` is not empty, and verify `turnstileToken` with Turnstile's siteverify when a key is set.
2. Limit sends per visitor (for example, 3 an hour per IP) and refuse bodies over about 200 KB.
3. Email the owner, with `forecastCsv` as an attachment when present, and keep no copy after sending.
4. Answer 200 on success; the app shows a confirmation. Any other status shows "could not send".

## Notify endpoint (`notifyUrl`)

The browser POSTs `{ "email", "lat", "lon", "lang" }`. The endpoint saves the email until the weather for that area is saved, sends
one email, then deletes the address. The app says so next to the box.
