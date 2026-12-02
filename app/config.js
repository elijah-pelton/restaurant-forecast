// Site settings. The host site (elijahpelton.com) can replace this file without touching the app.
window.FORECAST_CONFIG = {
  // Link to this app's source code. The AGPL licence asks that people using a hosted copy can get the source.
  sourceUrl: 'https://github.com/elijah-pelton/restaurant-forecast',
  // "Book a call" page.
  consultUrl: 'https://elijahpelton.com/consulting/',
  // POST endpoint that emails Elijah the visitor's request (JSON: name, email, note, summary, forecastCsv, lang).
  // Built on the site side. Empty = the Send button falls back to copying the summary and opening consultUrl.
  sendUrl: '',
  // Cloudflare Turnstile site key for the send form (free bot check). Empty = no widget; the endpoint should then rate-limit.
  turnstileSiteKey: '',
  // Saved-weather service base URL (see weather-cache/). Empty = the browser asks Open-Meteo directly.
  weatherProxy: '',
  // POST endpoint for "email me when my area's weather is ready" (JSON: email, lat, lon). Empty = the email box is hidden.
  notifyUrl: '',
  // Honesty test length: days of past forecast starts, and days between starts. 182 / 4 keeps a laptop run to a few minutes.
  backtestDays: 182,
  backtestStep: 4,
};
