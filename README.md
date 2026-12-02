# Restaurant forecasting

A free, open-source sales forecast for restaurants. Give it your daily sales history and your ZIP code, and it forecasts the next
21 days of net sales and guest checks, each with an 80% range. It then tests itself on your own past months (up to 6 in the browser) and tells you plainly how
far off it tends to be, next to a simple 4-week average (the same weekday over the last 4 weeks).

It was built for, and tested at, Lazy Mike's Delicatessen in Falls Church, Virginia. How it works and what it found there:
[docs/methods.md](docs/methods.md).

## Two ways to use it

**In a web browser (no install).** The `app/` folder is a static web page that runs the whole engine inside the visitor's browser,
using Pyodide. The sales file never leaves the visitor's computer. Build it with:

    python tools/build_app.py dist/forecast

then serve `dist/forecast/` from any static host. Site settings (consult link, optional form endpoints, optional saved-weather service)
are in `app/config.js`.

**On your own computer (Python 3.12).**

    cd engine
    pip install -e . -c constraints.txt
    restaurant-forecast --settings ../demo/settings.json --data ../demo/data --out out

That runs on the made-up demo restaurant in `demo/`. For your own restaurant, copy `demo/settings.json`, change the name, map position
and state, and point `--data` at your files.

## Your data

Only daily sales are required. One row per day:

    date,net_sales,checks
    2025-01-02,1843.50,212

Common POS column names (such as "Net Sales", "Business Date", "Orders", "Guest Count") are recognized. Optional extra files:

- `hourly_sales.csv`: `date,hour,net_sales,checks` gives breakfast, lunch, afternoon and dinner forecasts.
- `labor_hours.csv`: `date,job,hours` gives a labor-hours forecast by job.
- A special-dates file (`date,end_date,label,note`) for school days off, early dismissals and local events. See
  `app/templates/special_dates_template.csv`.

At least 6 months of history is needed; a year or more is better.

## Weather

Weather comes from [Open-Meteo](https://open-meteo.com/) (CC BY 4.0): past weather, the forecasts that were actually issued each
day (for an honest test), and 10-year normals. Downloads are saved in the cache folder and only missing days are fetched again.
Set `FORECAST_WEATHER_PROXY` to use your own saved-weather service instead of calling Open-Meteo directly. A small Cloudflare
Worker for that is in `weather-cache/`: it keeps one saved copy per area, so only the first visitor from an area waits.

## Tests

    cd engine && pytest              # engine, on the demo restaurant, no internet needed
    cd weather-cache && npm test     # saved-weather service

## Adding it to a website

See [docs/site-integration.md](docs/site-integration.md) for the optional "send my results" and "email me when ready" endpoints.

## Limits

The forecast is a planning aid, not a guarantee. It cannot see one-off events (a large catering order, a closure, road work) unless
you add them as special dates, and it learns only from your own history.

## Licence

GNU Affero General Public License v3.0 (`LICENSE`). You may use, change and share it, including commercially. If you run a changed
copy as a website or online service, you must offer its source code to the people who use it.
