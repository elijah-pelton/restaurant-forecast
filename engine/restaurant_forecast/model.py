"""Direct multi-horizon demand model (1..H days ahead) for one daily series.

Each training row = (forecast origin o, horizon h, target day t=o+h). Features use only
information known at o: recent level, same-weekday history, the calendar of t, and the
weather of t (live forecast for h <= cfg.weather_forecast_days, day-of-year normals after —
the same rule is used in training, backtest and live forecasting, so the model never sees
weather it would not have had). Target = log(y_t / 28-day level at o).
"""
import numpy as np
import pandas as pd
import lightgbm as lgb
from joblib import Parallel, delayed

from .weather import WCOLS

LGB_PARAMS = dict(objective="l2", learning_rate=0.05, n_estimators=400, num_leaves=15,
                  min_child_samples=30, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                  reg_lambda=1.0, verbose=-1, n_jobs=1)      # v0.3.2 settings (hand-set); presets below change only what they list

# Model settings by version. "v0.4.0" came out of the 2026-12-01 tuning round (25 combinations tuned on forecast starts
# Nov 2024 - May 2026, confirmed once on Jun - Nov 2026; see docs/methods.md). "v0.3.2" reproduces the
# previous version exactly, so the old model can still be run (or re-tested) from this package.
#   lgb          overrides on LGB_PARAMS
#   events       "on" = school-calendar inputs always used; "auto" = kept only if they beat the no-event model by 0.1 point
#   range_window days of recent backtest results used to calibrate the 80% ranges
MODEL_PRESETS = {
    "v0.4.0": dict(lgb=dict(num_leaves=7), events="on", range_window=120),
    "v0.3.2": dict(lgb={}, events="auto", range_window=90),
}
DEFAULT_PRESET = "v0.4.0"


def preset(name=None):
    name = name or DEFAULT_PRESET
    if name not in MODEL_PRESETS:
        raise ValueError(f"unknown model preset {name!r}; choose from {sorted(MODEL_PRESETS)}")
    return MODEL_PRESETS[name]


def lgb_params(name=None):
    return {**LGB_PARAMS, **preset(name)["lgb"]}
BASE_FEATS = ["h", "mom", "trend", "r_sdw1", "r_sdw4", "dow", "s1", "c1", "s2", "c2", "s3", "c3",
              "fed_hol", "fed_hol_nm", "pre_hol", "post_hol", "special", "days_to_xmas", "xmas_week",
              "thx_wk", "thx_near"]


def build_rows(y, origins, H, C, WB, wx_days, extra=None):
    """y: Series on a continuous daily index (NaN = closed/partial/future). WB: weather.WeatherBundle."""
    idx = y.index; v = y.values; n = len(v)
    pos = pd.Series(np.arange(n), index=idx)
    lvl7 = y.rolling(7, min_periods=4).mean().values
    lvl28 = y.rolling(28, min_periods=20).mean().values
    lvl91 = y.rolling(91, min_periods=60).mean().values
    oi = pos.reindex(origins).dropna().astype(int).values
    O = np.repeat(oi, H); h = np.tile(np.arange(1, H + 1), len(oi)); T = O + h
    keep = T < n; O, h, T = O[keep], h[keep], T[keep]
    k = np.ceil(h / 7).astype(int)
    sd = np.full((len(T), 4), np.nan)
    for i in range(4):
        j = T - 7 * (k + i); ok = j >= 0
        sd[ok, i] = v[j[ok]]
    R = pd.DataFrame({"origin": idx[O], "date": idx[T], "h": h,
                      "lvl28": lvl28[O], "mom": np.log(lvl7[O] / lvl28[O]),
                      "trend": np.log(lvl28[O] / lvl91[O]),
                      "sdw1": pd.DataFrame(sd).bfill(axis=1).iloc[:, 0].values,
                      "sdw4": np.nanmean(sd, axis=1), "y": v[T]})
    R["r_sdw1"] = np.log(R.sdw1 / R.lvl28); R["r_sdw4"] = np.log(R.sdw4 / R.lvl28)
    R["trimmed_6wk"] = trimmed_6wk(v, O, T, h)
    R = R.join(C, on="date")
    R[WCOLS] = WB.features(R.origin.values, R.date.values, R.h.values, wx_days).values
    R["wx_basis"] = np.where(R.h <= wx_days, "observed (oracle)" if WB.oracle else "forecast at lead", "normals")
    if extra is not None and len(extra.columns):
        R = R.join(extra, on="date")
    return R


def trimmed_6wk(v, O, T, h, weeks=6, search=18):
    """A common scheduling-software rule of thumb: same weekday over the last 6 weeks (searching up to
    18 weeks back), skipping zero / closed days, dropping the highest and lowest when 5+ remain, then averaging.
    Only weeks already known at the forecast origin are used."""
    k0 = np.ceil(h / 7).astype(int)
    M = np.full((len(T), search), np.nan)
    for i in range(search):
        j = T - 7 * (k0 + i); ok = j >= 0
        M[ok, i] = v[j[ok]]
    M[~(M > 0)] = np.nan
    out = np.full(len(T), np.nan)
    for r in range(len(T)):
        vals = M[r][~np.isnan(M[r])][:weeks]
        if len(vals) >= 5:
            vals = np.sort(vals)[1:-1]
        if len(vals):
            out[r] = vals.mean()
    return out


def fit(R, feats, params=None):
    tr = R[(R.y > 0) & (R.lvl28 > 0) & R.sdw4.notna()]   # y=0 days (e.g. before a channel launched) can't be logged
    return lgb.LGBMRegressor(**(params or LGB_PARAMS)).fit(tr[feats], np.log(tr.y / tr.lvl28))


def predict(m, R, feats):
    return np.exp(m.predict(R[feats])) * R.lvl28.values


def _fold(R, o, feats_sets, params=None):
    tr = R[R.date <= o]
    te = R[(R.origin == o) & R.y.notna()].copy()
    if te.empty:
        return None
    assert tr.date.max() <= o < te.date.min(), "train/test overlap"
    for name, fs in feats_sets.items():
        te[name] = predict(fit(tr, fs, params), te, fs)
    return te


FOLD_DONE = None   # optional callback, called once per finished forecast start when n_jobs == 1 (progress bars)


def backtest(R, origins, feats_sets, n_jobs=8, params=None):
    if n_jobs == 1:
        parts = []
        for o in origins:
            parts.append(_fold(R, o, feats_sets, params))
            if FOLD_DONE:
                FOLD_DONE()
    else:
        parts = Parallel(n_jobs=n_jobs)(delayed(_fold)(R, o, feats_sets, params) for o in origins)
    B = pd.concat([p for p in parts if p is not None])
    B["naive_4wk"] = B.sdw4
    B["naive_lastweek"] = B.sdw1
    return B


def wape(y, f):
    return 100 * np.abs(f - y).sum() / y.sum()


def score(B, col, by=None):
    g = B.groupby(by) if by else [(None, B)]
    rows = {k: {"WAPE%": wape(x.y, x[col]), "bias%": 100 * (x[col] - x.y).sum() / x.y.sum(), "n": len(x)}
            for k, x in g}
    return pd.DataFrame(rows).T


H_BUCKETS = [0, 7, 14, 21, 10_000]
H_LABELS = ["1-7", "8-14", "15-21", "22+"]


def interval_table_recent(B, col, end, window_days=90, qs=(0.1, 0.9)):
    """80% ranges from the most recent `window_days` of backtest results (by horizon bucket).
    In the Lazy Mike's 2025-26 test 90 days hit 80-81% real coverage; ranges learned from a whole year ran 88-94% (too wide).
    v0.4.0 uses 120 days (preset range_window): closest to 80% in the 2024-26 tuning round."""
    g = B[(B.date <= end) & (B.date > end - pd.Timedelta(days=window_days)) & (B.y > 0) & (B[col] > 0)]
    lr = np.log(g.y / g[col]); hb = pd.cut(g.h, H_BUCKETS, labels=H_LABELS)
    q = lr.groupby(hb, observed=True).quantile(list(qs)).unstack()
    q["sd"] = lr.groupby(hb, observed=True).std()
    return q


def apply_intervals(pred, h, q):
    hb = pd.cut(pd.Series(h), H_BUCKETS, labels=H_LABELS).astype(str).values
    lo = np.array([q.loc[b, 0.1] if b in q.index else q[0.1].mean() for b in hb])
    hi = np.array([q.loc[b, 0.9] if b in q.index else q[0.9].mean() for b in hb])
    sd = np.array([q.loc[b, "sd"] if b in q.index else q["sd"].mean() for b in hb])
    pred = np.asarray(pred, float)
    return pred * np.exp(lo), pred * np.exp(hi), pred * sd


def interval_table(B, col, qs=(0.1, 0.9)):
    lr = np.log(B.y / B[col])
    q = lr.groupby(B.h).quantile(list(qs)).unstack()
    q["sd"] = lr.groupby(B.h).std()
    return q
