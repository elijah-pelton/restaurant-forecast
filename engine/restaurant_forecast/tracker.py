"""Forecast archive + forecast-vs-actual scorecard.

Every run appends its forecast to <key>_forecast_history.csv. On the next run, those forecasts are
scored against the actuals that have since arrived. Until real history exists, the scorecard is seeded
with backtest forecasts (marked source='backtest') so the page is useful from day one.
"""
import os

import numpy as np
import pandas as pd

KEEP = ["net_sales", "net_sales_low80", "net_sales_high80", "checks", "checks_low80", "checks_high80", "labor_hours"]


def _read_history(path):
    """Forecast history with 'date'/'origin' as real dates on any pandas version (2.x or 3.x)."""
    A = pd.read_csv(path)
    for c in ("date", "origin"):
        if c in A:
            A[c] = pd.to_datetime(A[c].astype(str).str[:10], format="%Y-%m-%d", errors="coerce")
    return A


def archive(fc, run_id, origin, path, model_tag="current"):
    A = fc[[c for c in KEEP if c in fc]].copy()
    A.insert(0, "h", fc.h); A.index.name = "date"
    A = A.reset_index(); A["date"] = pd.to_datetime(A["date"]).dt.strftime("%Y-%m-%d")
    A.insert(0, "origin", str(pd.Timestamp(origin).date())); A.insert(0, "run_id", run_id)
    A.insert(0, "model_tag", model_tag)
    A["source"] = "live"
    if os.path.exists(path):
        old = _read_history(path)
        old = old[old.run_id != run_id]
        for c in ("date", "origin"):
            old[c] = old[c].dt.strftime("%Y-%m-%d")
        A = pd.concat([old, A])
    A.to_csv(path, index=False)
    return A


PROMOTE_MIN_DAYS = 28        # challenger must be scored on at least this many shared days
PROMOTE_MARGIN_PTS = 0.3     # ...and beat the champion's schedule-window miss by at least this many points on BOTH targets


def compare_versions(history_path, S, champion=None, windows={"order day (9-11)": (9, 11), "schedule week (14-20)": (14, 20)}):
    """Side-by-side live accuracy of every model version in the forecast history, on the days and lead times they share.
    Returns one row per (version, metric, window) with wape, days scored, and a promote_ok flag for challengers."""
    if not os.path.exists(history_path):
        return pd.DataFrame()
    A = _read_history(history_path)
    if "model_tag" not in A or A.model_tag.nunique() < 1:
        return pd.DataFrame()
    A = A.sort_values("run_id").drop_duplicates(["model_tag", "date", "h"], keep="last")
    rows = []
    for t in ("net_sales", "checks"):
        act = S[t].dropna()
        for wn, (a, b) in windows.items():
            g = A[A.h.between(a, b) & A.date.isin(act.index)]
            if g.empty:
                continue
            shared = g.groupby(["date", "h"]).model_tag.nunique()
            shared = shared[shared == g.model_tag.nunique()].index
            g = g.set_index(["date", "h"]).loc[lambda x: x.index.isin(shared)].reset_index()
            for tag, gg in g.groupby("model_tag"):
                y = act.reindex(gg.date).values
                rows.append(dict(model_tag=tag, metric=t, window=wn, days=int(gg.date.nunique()),
                                 wape_pct=100 * np.abs(gg[t].values - y).sum() / y.sum()))
    V = pd.DataFrame(rows)
    if V.empty or V.model_tag.nunique() < 2 or champion is None:
        return V
    ch = V[(V.model_tag == champion) & (V.window.str.startswith("schedule"))].set_index("metric").wape_pct
    ok = {}
    for tag, g in V[V.window.str.startswith("schedule")].groupby("model_tag"):
        if tag == champion:
            continue
        gi = g.set_index("metric")
        ok[tag] = bool((gi.days.min() >= PROMOTE_MIN_DAYS) and all(gi.wape_pct[m] <= ch[m] - PROMOTE_MARGIN_PTS for m in gi.index if m in ch))
    V["promote_ok"] = V.model_tag.map(ok)
    return V


def scorecard(history_path, S, BT, days=28, horizons=(1, 10, 14)):
    """One row per recent actual day: actual vs the forecast made h days earlier, for each h."""
    last = S.index[S.status.eq("open")].max()
    recent = S.loc[last - pd.Timedelta(days=days - 1):last]
    rows = []
    live = _read_history(history_path) if os.path.exists(history_path) else None
    for t in ("net_sales", "checks"):
        B = BT[t]
        for h in horizons:
            # backtest origins are every few days, so the replay uses lead times within ±1 day of h
            src = B[B.h.between(max(1, h - 1), h + 1)].groupby("date").agg(pred=("model", "mean"))
            src["source"] = "backtest"
            if live is not None:
                lv = live[live.h == h].groupby("date").agg(pred=(t, "last"))
                lv["source"] = "live"
                src = pd.concat([src[~src.index.isin(lv.index)], lv])
            for d in recent.index:
                if d in src.index and pd.notna(S.at[d, t]):
                    rows.append(dict(date=d, metric=t, h=h, actual=S.at[d, t], forecast=src.at[d, "pred"],
                                     source=src.at[d, "source"]))
    T = pd.DataFrame(rows)
    if T.empty:
        return T, T
    T["error_pct"] = 100 * (T.forecast - T.actual) / T.actual
    # alert when the miss is bigger than 2x this horizon's typical miss in the backtest
    typ = {(t, h): 100 * (BT[t][BT[t].h == h].model - BT[t][BT[t].h == h].y).abs().sum() / BT[t][BT[t].h == h].y.sum()
           for t in ("net_sales", "checks") for h in horizons}
    T["typical_miss_pct"] = [typ[(m, h)] for m, h in zip(T.metric, T.h)]
    T["alert"] = T.error_pct.abs() > 2 * T.typical_miss_pct
    summary = T.groupby(["metric", "h"])[["forecast", "actual", "alert", "typical_miss_pct"]].apply(lambda g: pd.Series({
        "days": len(g), "wape_pct": 100 * (g.forecast - g.actual).abs().sum() / g.actual.sum(),
        "bias_pct": 100 * (g.forecast - g.actual).sum() / g.actual.sum(), "alerts": int(g.alert.sum()),
        "typical_miss_pct": g.typical_miss_pct.iloc[0]})).reset_index()
    return T, summary
