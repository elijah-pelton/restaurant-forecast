"""Item-level prep / order quantities.

Item units on day t = (units per check for that item and weekday, trailing `weeks` weeks as of the
forecast origin) x (forecast checks on t). Safety stock comes from how wrong this has actually been
in the backtest at the relevant lead time — not from an assumed distribution.
"""
import numpy as np
import pandas as pd

Z = {0.80: 0.84, 0.90: 1.28, 0.95: 1.645, 0.98: 2.05}


def item_daily(raw, S, coverage=0.90, max_items=120, recent_days=90):
    I = raw["items"].copy()
    I["item_name"] = I.item_name.fillna("(open item)")
    Q = I.pivot_table(index="business_date", columns="item_name", values="quantity", aggfunc="sum").fillna(0)
    Q = Q.reindex(S.index)
    Q.loc[~S.status.eq("open")] = np.nan
    last = S.index[S.status.eq("open")].max()
    rec = Q.loc[last - pd.Timedelta(days=recent_days):last].sum().sort_values(ascending=False)
    rec = rec[rec > 0]
    alive = Q.loc[last - pd.Timedelta(days=27):last].sum() > 0
    rec = rec[alive.reindex(rec.index).fillna(False)]
    keep = list(rec.index[: min(max_items, int(np.searchsorted((rec.cumsum() / rec.sum()).values, coverage)) + 1)])
    cat = I.groupby("item_name").sales_category.agg(lambda s: s.dropna().mode().iloc[0] if s.notna().any() else "")
    return Q[keep], cat.reindex(keep).fillna("")


def _rates(Q, checks, origin, weeks):
    w = slice(origin - pd.Timedelta(weeks=weeks) + pd.Timedelta(days=1), origin)
    q = Q.loc[w]; c = checks.loc[w]
    ok = c.notna() & q.notna().all(axis=1)
    q, c = q[ok], c[ok]
    dow = q.index.day_of_week
    num = q.groupby(dow).sum(); den = c.groupby(dow).sum()
    return num.div(den, axis=0)                     # rows = weekday, cols = item


def forecast_items(Q, checks_hist, fc_checks, origin, weeks=8):
    R = _rates(Q, checks_hist, origin, weeks)
    dow = fc_checks.index.day_of_week
    P = pd.DataFrame(R.reindex(dow).values * fc_checks.values[:, None], index=fc_checks.index, columns=Q.columns)
    return P.clip(lower=0)


def backtest_items(Q, checks_hist, Bc, weeks=8):
    """Bc: checks backtest (origin, date, h, model). Returns long table of item predictions vs actuals."""
    parts = []
    for o, g in Bc.groupby("origin"):
        R = _rates(Q, checks_hist, o, weeks)
        g = g[g.date.isin(Q.index)]
        pred = R.reindex(g.date.dt.day_of_week).values * g.model.values[:, None]
        act = Q.reindex(g.date).values
        # naive: average of the item's last 4 same-weekday values known at the origin
        nv = np.full_like(pred, np.nan, dtype=float)
        for i, (d, h) in enumerate(zip(g.date, g.h)):
            k = int(np.ceil(h / 7))
            lags = [d - pd.Timedelta(days=7 * (k + j)) for j in range(4)]
            nv[i] = np.nanmean(Q.reindex(lags).values, axis=0)
        df = pd.DataFrame({"origin": np.repeat(o, pred.size), "date": np.repeat(g.date.values, Q.shape[1]),
                           "h": np.repeat(g.h.values, Q.shape[1]), "item": np.tile(Q.columns, len(g)),
                           "pred": pred.ravel(), "naive": nv.ravel(), "y": act.ravel()})
        parts.append(df)
    B = pd.concat(parts)
    return B[B.y.notna() & B.pred.notna()]


def item_stats(B, order_h, window=7):
    """Per-item error statistics from the item backtest (saved weekly, reused nightly)."""
    near = B[B.h.between(max(1, order_h - 2), order_h + 2)]
    sd_day = (near.y - near.pred).groupby(near.item).std()
    Bw = B[B.h.between(order_h, order_h + window - 1)]
    wsum = Bw.groupby(["origin", "item"]).agg(y=("y", "sum"), p=("pred", "sum"), n=("y", "size"))
    wsum = wsum[wsum.n == wsum.n.max()]
    sd_win = (wsum.y - wsum.p).groupby(level="item").std()
    acc = B.groupby("item")[["pred", "y", "naive"]].apply(lambda g: pd.Series({
        "wape_pct": 100 * (g.pred - g.y).abs().sum() / max(g.y.sum(), 1e-9),
        "naive_wape_pct": 100 * (g.naive - g.y).abs().sum() / max(g.y.sum(), 1e-9),
        "bias_pct": 100 * (g.pred - g.y).sum() / max(g.y.sum(), 1e-9)}))
    win_acc = 100 * (wsum.p - wsum.y).abs().groupby(level="item").sum() / wsum.y.groupby(level="item").sum().clip(lower=1e-9)
    acc["order_window_wape_pct"] = win_acc
    return pd.DataFrame({"sd_day": sd_day, "sd_win": sd_win}).join(acc, how="outer")


def item_plan_from_stats(P, stats, cats, order_h, service=0.90, window=7):
    z = Z[service]
    daily = P.stack().rename("units").reset_index()
    daily.columns = ["date", "item", "units"]
    daily["safety_units"] = z * daily.item.map(stats.sd_day).fillna(0)
    daily["prep_par"] = np.ceil(daily.units + daily.safety_units)
    daily["category"] = daily.item.map(cats)
    hs = P.index[order_h - 1: order_h - 1 + window]
    order = pd.DataFrame({"category": cats, "forecast_units": P.loc[hs].sum(),
                          "safety_units": z * stats.sd_win.reindex(P.columns).fillna(0)})
    order["order_qty"] = np.ceil(order.forecast_units + order.safety_units)
    order = order.join(stats[["wape_pct", "naive_wape_pct", "bias_pct", "order_window_wape_pct"]]).sort_values("forecast_units", ascending=False)
    order.index.name = "item"
    order.attrs.update(window_start=str(hs[0].date()), window_end=str(hs[-1].date()), service_level=service)
    return daily, order


def item_plan(P, B, cats, order_h, service=0.90, window=7):
    """Daily quantities + safety stock, and an order-window total (order_h .. order_h+window-1)."""
    return item_plan_from_stats(P, item_stats(B, order_h, window), cats, order_h, service, window)
