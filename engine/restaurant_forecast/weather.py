"""Weather inputs from Open-Meteo, built so the model only ever sees weather it could have known.

For a forecast made at origin o for target day t = o + h:
  * h <= wx_days (7): the weather FORECAST issued about h days before t (Previous Runs API archive, Jan 2024 on;
    live runs use the current forecast) — so training, backtest and production all use real forecasts, not hindsight.
  * h >  wx_days:     day-of-year weather normals (10-year average).
  * snow on the ground: the depth OBSERVED on the origin day (a manager knows it; forecasts don't carry it).
All daily features are computed from hourly values by one function, identically for observed, forecast and normals.
"""
import os
import time

import numpy as np
import pandas as pd
import requests

_PREFIX = os.environ.get("OPEN_METEO_HOST_PREFIX", "")   # e.g. "customer-" for a paid Open-Meteo plan (with OPEN_METEO_API_KEY)
ARCHIVE = f"https://{_PREFIX}archive-api.open-meteo.com/v1/archive"
FORECAST = f"https://{_PREFIX}api.open-meteo.com/v1/forecast"
PREVIOUS = f"https://{_PREFIX}previous-runs-api.open-meteo.com/v1/forecast"
# Optional saved-weather service (see weather-cache/): one base URL that answers /archive, /forecast and /previous with the same
# parameters as Open-Meteo and keeps a saved copy per area, so repeat visitors from one area don't wait for the downloads.
_PROXY = os.environ.get("FORECAST_WEATHER_PROXY", "").rstrip("/")
if _PROXY:
    ARCHIVE, FORECAST, PREVIOUS = f"{_PROXY}/archive", f"{_PROXY}/forecast", f"{_PROXY}/previous"
HOURLY_VARS = ["temperature_2m", "apparent_temperature", "precipitation", "snowfall", "wind_speed_10m"]
FCOLS = ["temperature_2m_max", "temperature_2m_min", "apparent_temperature_max", "precipitation_sum", "snowfall_sum",
         "precipitation_hours", "wind_speed_10m_max", "biz_precip_mm", "biz_snow_cm", "biz_temp_mean"]
WCOLS = FCOLS + ["snow3", "snow_depth_origin"]
BIZ_HOURS = (7, 20)   # 7 am - 9 pm local: "weather during service"
REFETCH_DAYS = 10     # each run re-downloads only the last ~10 days (recent values get revised); older days come from the cache
CHUNK_DAYS = 366      # first-time history downloads go in yearly pieces with a pause, to stay inside the free tier's limits
PAUSE_S = float(os.environ.get("OPEN_METEO_PAUSE_S", "1.5"))


class WeatherUnavailable(RuntimeError):
    pass


NET_ERRORS = (requests.RequestException, WeatherUnavailable)   # anything that means 'could not get weather right now'


def _request(url, cfg, retries=None, **params):
    """GET with polite retries. 429 / 5xx: wait (honouring Retry-After) and retry; other 4xx: fail at once.
    OPEN_METEO_TIMEOUT_S / OPEN_METEO_RETRIES shorten the waits (the browser app uses this so a stuck request can't stall a run)."""
    if os.environ.get("FORECAST_WEATHER_OFFLINE") == "1":     # demo / tests: use only the saved weather
        raise requests.ConnectionError("offline mode: using saved weather only")
    retries = retries or int(os.environ.get("OPEN_METEO_RETRIES", "5"))
    timeout = float(os.environ.get("OPEN_METEO_TIMEOUT_S", "180"))
    p = dict(latitude=cfg.latitude, longitude=cfg.longitude, timezone=cfg.timezone, **params)
    if os.environ.get("OPEN_METEO_API_KEY"):
        p["apikey"] = os.environ["OPEN_METEO_API_KEY"]
    last = None
    for i in range(retries):
        try:
            try:
                r = requests.get(url, params=p, timeout=timeout)
            except requests.RequestException:
                raise
            except Exception as e:   # in a browser (Pyodide) a failed download raises a JavaScript error, not a requests one
                raise requests.ConnectionError(f"{type(e).__name__}: {e}") from e
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("Retry-After") or 0) or min(60.0, 5.0 * 2 ** i)
                last = requests.HTTPError(f"{r.status_code} from {url.split('/')[2]}", response=r)
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            last = e
            if getattr(e, "response", None) is not None and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                break
            time.sleep(min(60.0, 2.0 * 2 ** i))
    raise last


def _chunks(start, end, days=CHUNK_DAYS):
    s = pd.Timestamp(start)
    while s <= pd.Timestamp(end):
        e = min(pd.Timestamp(end), s + pd.Timedelta(days=days - 1))
        yield s, e
        s = e + pd.Timedelta(days=1)


def _incremental(cache_path, start, end, fetch_range):
    """Read the cache, download only missing/recent days (yearly chunks), save after EVERY chunk so nothing
    downloaded is lost if a later step fails. Returns (frame, warning or None)."""
    cached = pd.read_csv(cache_path, index_col=0, parse_dates=True) if os.path.exists(cache_path) else None
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if cached is not None and len(cached) and cached.index.min() <= start:
        fetch_from = max(start, cached.index.max() - pd.Timedelta(days=REFETCH_DAYS))
    else:
        fetch_from, cached = start, (cached if cached is not None and len(cached) else None)
    D = cached
    try:
        for i, (a, b) in enumerate(_chunks(fetch_from, end)):
            if i:
                time.sleep(PAUSE_S)
            part = fetch_range(a, b)
            D = part if D is None else pd.concat([D[(D.index < a) | (D.index > b)], part]).sort_index()
            D.to_csv(cache_path)                     # persist progress immediately
        return D, None
    except NET_ERRORS as e:
        if D is None or not len(D):
            raise WeatherUnavailable(f"weather service unreachable and no saved weather ({e})")
        return D, f"weather service unreachable ({type(e).__name__}: {e}); used saved weather through {D.index.max().date()}"


def daily_from_hourly(hh):
    """hh: hourly frame with columns time + HOURLY_VARS (any suffix already stripped)."""
    hh = hh.copy()
    hh["ts"] = pd.to_datetime(hh["time"]); hh["date"] = hh.ts.dt.normalize(); hh["hr"] = hh.ts.dt.hour
    for v in HOURLY_VARS:
        if v not in hh:
            hh[v] = np.nan
        hh[v] = pd.to_numeric(hh[v], errors="coerce")
    g = hh.groupby("date")
    D = pd.DataFrame({"temperature_2m_max": g.temperature_2m.max(), "temperature_2m_min": g.temperature_2m.min(),
                      "apparent_temperature_max": g.apparent_temperature.max(), "precipitation_sum": g.precipitation.sum(min_count=1),
                      "snowfall_sum": g.snowfall.sum(min_count=1),
                      "precipitation_hours": hh.assign(w=(hh.precipitation >= 0.1).astype(float).where(hh.precipitation.notna())).groupby("date").w.sum(min_count=1),
                      "wind_speed_10m_max": g.wind_speed_10m.max()})
    b = hh[hh.hr.between(*BIZ_HOURS)].groupby("date")
    D["biz_precip_mm"] = b.precipitation.sum(min_count=1); D["biz_snow_cm"] = b.snowfall.sum(min_count=1)
    D["biz_temp_mean"] = b.temperature_2m.mean()
    full = g.size() >= 20
    D = D[full]
    D.index = pd.DatetimeIndex(D.index, name="date")
    return D


def get_observed(cfg, start, end, cache_dir="cache"):
    """Observed daily weather (archive) + observed snow depth, downloaded incrementally and cached."""
    os.makedirs(cache_dir, exist_ok=True)

    def fetch(a, b):
        j = _request(ARCHIVE, cfg, hourly=",".join(HOURLY_VARS + ["snow_depth"]), start_date=str(a.date()), end_date=str(b.date()))
        hh = pd.DataFrame(j["hourly"])
        D = daily_from_hourly(hh)
        D["snow_depth_obs"] = hh.assign(date=pd.to_datetime(hh.time).dt.normalize()).groupby("date").snow_depth.max()
        return D.dropna(subset=["temperature_2m_max"])
    D, warn = _incremental(os.path.join(cache_dir, f"weather_obs_{cfg.key}.csv"), start, end, fetch)
    D.attrs["weather_warning"] = warn
    return D


def get_lead_forecasts(cfg, start, end, max_lead=7, cache_dir="cache"):
    """{h: daily features of the forecast issued ~h days before each date} from the Previous Runs archive.
    ONE request per chunk for all lead times (was one per lead time), incremental and cached."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"weather_leads_{cfg.key}.csv")

    def fetch(a, b):
        j = _request(PREVIOUS, cfg, hourly=",".join(f"{v}_previous_day{h}" for h in range(1, max_lead + 1) for v in HOURLY_VARS),
                     start_date=str(a.date()), end_date=str(b.date()))
        hh = pd.DataFrame(j["hourly"]); parts = []
        for h in range(1, max_lead + 1):
            cols = {f"{v}_previous_day{h}": v for v in HOURLY_VARS}
            sub = hh[["time"] + [c for c in cols if c in hh]].rename(columns=cols)
            Dh = daily_from_hourly(sub)
            Dh.columns = [f"{c}__lead{h}" for c in Dh.columns]
            parts.append(Dh)
        return pd.concat(parts, axis=1)
    D, warn = _incremental(path, start, end, fetch)
    out = {}
    for h in range(1, max_lead + 1):
        cols = [c for c in D.columns if c.endswith(f"__lead{h}")]
        Dh = D[cols].rename(columns=lambda c: c.split("__lead")[0]).dropna(subset=["temperature_2m_max"])
        out[h] = Dh
    out["_warning"] = warn
    return out


def get_live_forecast(cfg, cache_dir="cache"):
    """Current forecast, next 16 days, same daily features."""
    j = _request(FORECAST, cfg, hourly=",".join(HOURLY_VARS), past_days=2, forecast_days=16)
    return daily_from_hourly(pd.DataFrame(j["hourly"]))


def get_normals(cfg, years=10, cache_dir="cache"):
    """Day-of-year normals (±7-day window) of FCOLS from the last `years` full years of observations.
    Downloaded once (yearly pieces, saved as they arrive), then read from the cache."""
    os.makedirs(cache_dir, exist_ok=True)
    p = os.path.join(cache_dir, f"weather_normals_v2_{cfg.key}.csv")
    if os.path.exists(p):
        return pd.read_csv(p, index_col=0)
    y1 = pd.Timestamp.today().year - 1

    def fetch(a, b):
        j = _request(ARCHIVE, cfg, hourly=",".join(HOURLY_VARS), start_date=str(a.date()), end_date=str(b.date()))
        return daily_from_hourly(pd.DataFrame(j["hourly"]))
    D, warn = _incremental(os.path.join(cache_dir, f"weather_normals_raw_{cfg.key}.csv"),
                           f"{y1 - years + 1}-01-01", f"{y1}-12-31", fetch)
    if warn:
        raise WeatherUnavailable("could not finish downloading the weather normals: " + warn)
    D["snow3"] = D.snowfall_sum.rolling(3, min_periods=1).sum()
    D["doy"] = np.minimum(D.index.day_of_year, 365)
    by = D.groupby("doy")[FCOLS + ["snow3"]].mean()
    ext = pd.concat([by.iloc[-7:], by, by.iloc[:7]])
    N = ext.rolling(15, center=True).mean().iloc[7:-7]
    N.index = by.index
    N.to_csv(p)
    return N


def normals_for(dates, N):
    doy = np.minimum(pd.DatetimeIndex(dates).day_of_year, 365)
    return pd.DataFrame(N.loc[doy].values, index=pd.DatetimeIndex(dates), columns=N.columns)


def build_bundle(cfg, cal, last, live=True, oracle=False, cache_dir="cache", log=print):
    """Fetch everything for one run. live=False for as-of / research runs (no live forecast: archived forecasts only)."""
    warnings = []
    start = cal[0] - pd.Timedelta(days=7)
    end_obs = min(pd.Timestamp.now().normalize(), cal[-1])
    obs = get_observed(cfg, start, end_obs, cache_dir)
    if obs.attrs.get("weather_warning"):
        warnings.append(obs.attrs["weather_warning"])
    if not live:
        obs = obs[obs.index <= last]
    leads = get_lead_forecasts(cfg, max(start, pd.Timestamp("2024-01-01")), cal[-1] if not live else end_obs,
                               max_lead=cfg.weather_forecast_days, cache_dir=cache_dir)
    if leads.get("_warning"):
        warnings.append("archived forecasts: " + leads["_warning"])
    N = normals_for(cal, get_normals(cfg, cache_dir=cache_dir))
    lv = None
    if live:
        lp = os.path.join(cache_dir, f"weather_live_{cfg.key}.csv")
        try:
            lv = get_live_forecast(cfg, cache_dir)
            lv.to_csv(lp)
        except NET_ERRORS as e:
            if os.path.exists(lp) and (time.time() - os.path.getmtime(lp)) < 2 * 86400:
                lv = pd.read_csv(lp, index_col=0, parse_dates=True)
                warnings.append(f"live weather forecast unreachable ({type(e).__name__}); used the saved forecast from "
                                f"{pd.Timestamp(os.path.getmtime(lp), unit='s').strftime('%Y-%m-%d %H:%M')} UTC")
            else:
                warnings.append(f"live weather forecast unreachable ({type(e).__name__}); days 1-7 use seasonal normals")
    WB = WeatherBundle(obs, leads, N, live=lv, live_origin=last if live else None, oracle=oracle)
    WB.warning = "; ".join(warnings) or None
    if WB.warning:
        log("WARNING: " + WB.warning)
    return WB


class WeatherBundle:
    """Everything build_rows needs to give each (origin, target) row the weather known at the origin."""

    def __init__(self, observed, leads, normals_by_date, live=None, live_origin=None, oracle=False):
        self.obs = observed; self.leads = leads; self.N = normals_by_date
        self.live = live; self.live_origin = live_origin; self.oracle = oracle
        self.warning = None

    def features(self, origins, targets, h, wx_days):
        o = pd.DatetimeIndex(origins); t = pd.DatetimeIndex(targets); h = np.asarray(h)
        X = pd.DataFrame(index=range(len(t)), columns=FCOLS, dtype=float)
        nf = self.N.reindex(t)[FCOLS].values
        X.loc[:, FCOLS] = nf
        for k in range(1, wx_days + 1):
            m = h == k
            if not m.any():
                continue
            src = self.obs if self.oracle else self.leads.get(k)
            vals = src.reindex(t[m])[FCOLS].values if src is not None else np.full((m.sum(), len(FCOLS)), np.nan)
            if self.live is not None and self.live_origin is not None:      # live run: today's forecast for future days
                lm = (o[m] == self.live_origin)
                if lm.any():
                    vals[lm] = self.live.reindex(t[m][lm])[FCOLS].values
            sub = X.loc[m, FCOLS].values.astype(float)
            X.loc[m, FCOLS] = np.where(np.isnan(vals.astype(float)), sub, vals)   # a missing forecast column falls back to normals
        # snow over t-2..t: observed for days <= origin, otherwise the forecast/normal already chosen for t only
        obs_sf = self.obs.snowfall_sum
        prior = np.zeros(len(t))
        for i in (1, 2):
            di = t - pd.Timedelta(days=i)
            prior += np.where(di <= o, obs_sf.reindex(di).fillna(0).values, 0.0)
        X["snow3"] = X.snowfall_sum.values + prior
        X["snow_depth_origin"] = self.obs.snow_depth_obs.reindex(o).fillna(0).values
        return X.astype(float)

    def display(self, dates):
        """Weather to show on the dashboard for forecast dates (live forecast first, then normals)."""
        d = pd.DatetimeIndex(dates)
        D = self.N.reindex(d)[FCOLS].copy(); D["basis"] = "seasonal normals"
        if self.live is not None:
            lv = self.live.reindex(d)[FCOLS]
            have = lv.notna().all(axis=1)
            D.loc[have, FCOLS] = lv[have].values; D.loc[have, "basis"] = "weather forecast"
        return D
