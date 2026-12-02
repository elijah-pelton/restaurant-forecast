# Saved-weather service

A small Cloudflare Worker that sits between the forecasting app and Open-Meteo. It answers `/archive`, `/previous` and `/forecast`
with the same parameters and JSON as Open-Meteo, and keeps a saved copy per area in R2. The first visitor from an area waits for the
downloads (usually 1 to 3 minutes); later visitors from the same area get the saved copy in seconds.

- **Area:** the map position rounded to 0.1 degree (about 11 km). Only the rounded position is sent to Open-Meteo or stored.
  No visitor data, IP address or sales data is stored.
- **Saved by month.** A month is kept for good once it is old enough not to change (10 days for past weather, 3 days for past
  forecasts). Recent months are fetched again after 6 hours.
- **Live forecast** is kept in the edge cache for one hour.
- **Checks:** only the weather variables the engine uses are allowed, at most 400 days per request, GET only, and browser access only
  from the sites listed in `ALLOWED_ORIGINS`.

## Set up

1. Create the bucket: `npx wrangler r2 bucket create forecast-weather-cache`
2. Put your site in `ALLOWED_ORIGINS` in `wrangler.toml`.
3. Deploy: `npx wrangler deploy`
4. Put the Worker's address in the app's `config.js` as `weatherProxy` (or set `FORECAST_WEATHER_PROXY` for the Python engine).

Optional: for a paid Open-Meteo plan, `npx wrangler secret put OPEN_METEO_API_KEY`.

## Tests

    npm test

Open-Meteo's free plan is for non-commercial use. Check their terms for your use and credit them: weather data by
[Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
