"""Measure how much each local event moved sales, using out-of-sample forecasts as the counterfactual.

For every day from `start` on, the model (WITHOUT event inputs) is retrained using only data before
the forecast origin and predicts days 1-7 ahead. On each event day, effect = actual / forecast - 1,
averaged over that event's days; a 90% interval comes from a day-level bootstrap.
"""
import numpy as np
import pandas as pd

from .calendar_features import calendar_features
from .data import build_daily, load_toast_export
from .events import event_features
from .model import BASE_FEATS, backtest, build_rows, lgb_params
from .weather import WCOLS, build_bundle


def event_effect_study(export_path, cfg, city_groups=None, start="2025-01-15", step=1, max_h=7,
                       cache_dir="cache", n_jobs=8, seed=0):
    raw = load_toast_export(export_path)
    last = raw["daily"].business_date.max()
    S = build_daily(raw, cfg, last); cal = S.index
    closed = list(S.index[S.status.isin(["closed", "partial"])])
    WB = build_bundle(cfg, cal, last, live=False, cache_dir=cache_dir)
    C = calendar_features(cal, cfg)
    E = event_features(cfg, cal)
    origins = list(pd.date_range(start, last - pd.Timedelta(days=1), freq=f"{step}D"))
    feats = BASE_FEATS + WCOLS
    rng = np.random.default_rng(seed)
    out, resid = [], {}
    for t in ["net_sales", "checks"]:
        R = build_rows(S[t], [d for d in cal if d >= cal[0] + pd.Timedelta(days=35)], max_h, C, WB,
                       cfg.weather_forecast_days, None)
        R = R[~R.date.isin(closed)]
        B = backtest(R, origins, {"model": feats}, n_jobs=n_jobs, params=lgb_params(getattr(cfg, "model_preset", None)))
        d = B.groupby("date").agg(y=("y", "first"), f=("model", "mean"))
        d["r"] = d.y / d.f - 1
        resid[t] = d
        for c in E.columns:
            days = E.index[E[c] > 0].intersection(d.index)
            if len(days) == 0:
                continue
            r = d.loc[days, "r"].values
            boots = [rng.choice(r, len(r)).mean() for _ in range(2000)] if len(r) > 1 else [r[0]]
            out.append(dict(target=t, event=c, n_days=len(r), effect_pct=100 * r.mean(),
                            lo90=100 * np.percentile(boots, 5), hi90=100 * np.percentile(boots, 95),
                            dollars_per_day=(d.loc[days, "y"] - d.loc[days, "f"]).mean()))
        base = d.r.values
        out.append(dict(target=t, event="(all days, for reference)", n_days=len(base), effect_pct=100 * base.mean(),
                        lo90=np.nan, hi90=np.nan, dollars_per_day=(d.y - d.f).mean()))
    T = pd.DataFrame(out)
    T["clear_effect"] = (T.lo90 > 0) | (T.hi90 < 0)
    return T, resid, E
