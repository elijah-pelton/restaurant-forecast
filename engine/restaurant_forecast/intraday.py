"""Same-day re-forecast: update the rest of today from how the day is pacing so far.

pace      = actual so far / (day forecast x usual share of the day done by this hour)
rest      = day forecast x (1 - usual share)            (the original plan for the rest of the day)
updated   = rest x pace ** beta[cutoff]
beta is learned per cutoff hour from history (how much of the morning's pace really carries into the
afternoon). beta=0 -> ignore the morning; beta=1 -> assume the whole day runs at the morning's pace.
Shares come from the same weekday over the trailing 12 weeks before each day (no peeking ahead).
"""
import numpy as np
import pandas as pd


def _biz_hour(h):
    return h + 24 if h < 4 else h


def hourly_matrix(H, metric):
    X = H.assign(bh=H.hour_opened.map(_biz_hour)).pivot_table(index="business_date", columns="bh", values=metric,
                                                                aggfunc="sum").fillna(0)
    return X.reindex(columns=range(4, 28), fill_value=0)


def usual_shares(X, day, open_days, weeks=12):
    """Mean hourly share of the day for `day`'s weekday over the trailing window (strictly before day)."""
    w = X[(X.index < day) & (X.index >= day - pd.Timedelta(weeks=weeks)) & (X.index.day_of_week == day.day_of_week)
          & X.index.isin(open_days)]
    tot = w.sum(axis=1)
    w = w[tot > 0]
    return (w.sum() / w.sum().sum()) if len(w) else None


def _pairs(X, day_fc, open_days, cutoff):
    rows = []
    for d, f in day_fc.items():
        if d not in X.index or d not in open_days or not np.isfinite(f) or f <= 0:
            continue
        sh = usual_shares(X, d, open_days)
        if sh is None:
            continue
        s_done = sh.loc[:cutoff - 1].sum()
        done = X.loc[d, :cutoff - 1].sum(); rest_act = X.loc[d, cutoff:].sum()
        rest_plan = f * (1 - s_done)
        if s_done <= 0 or done <= 0 or rest_plan <= 0 or rest_act <= 0:
            continue
        rows.append(dict(date=d, cutoff=cutoff, pace=done / (f * s_done), rest_plan=rest_plan, rest_act=rest_act))
    return pd.DataFrame(rows)


TRIGGER = 0.20   # update only when the day is running >20% above or below plan (fixed rule, not tuned)


def _beta(P):
    lp, lr = np.log(P.pace), np.log(P.rest_act / P.rest_plan)
    return float(np.clip((lp * lr).sum() / max((lp ** 2).sum(), 1e-12), 0, 1))


def _w(pred, act):
    return 100 * (pred - act).abs().sum() / act.sum()


def fit_intraday(H, BT, S, cutoffs=(11, 13, 15), max_h=3, metrics=("net_sales", "checks"), trigger=TRIGGER):
    """Learn the carry-over (beta) per cutoff on clearly off-pace days, from forecasts made 1-3 days ahead.
    Scored honestly: beta learned on the earlier half of the year, scored on the later half."""
    open_days = set(S.index[S.status.eq("open")])
    params, evals = {}, []
    lt = np.log(1 + trigger)
    for m in metrics:
        X = hourly_matrix(H, m)
        day_fc = BT[m][BT[m].h <= max_h].groupby("date").model.mean()
        for c in cutoffs:
            P = _pairs(X, day_fc, open_days, c)
            if len(P) < 60:
                continue
            P["off"] = np.log(P.pace).abs() > lt
            half = P.date.quantile(0.5)
            tr, te = P[P.date <= half], P[P.date > half]
            if tr.off.sum() < 10 or te.off.sum() < 5:
                continue
            b_tr = _beta(tr[tr.off])
            upd = np.where(te.off, te.rest_plan * te.pace ** b_tr, te.rest_plan)
            upd = pd.Series(upd, index=te.index)
            o = te.off
            evals.append(dict(metric=m, cutoff_hour=c, trigger_pct=100 * trigger, test_days=len(te),
                              test_days_triggered=int(o.sum()), beta_learned_first_half=round(b_tr, 2),
                              offpace_wape_no_update=_w(te.rest_plan[o], te.rest_act[o]), offpace_wape_updated=_w(upd[o], te.rest_act[o]),
                              alldays_wape_no_update=_w(te.rest_plan, te.rest_act), alldays_wape_updated=_w(upd, te.rest_act)))
            params[(m, c)] = _beta(P[P.off])     # live setting: learned on all off-pace days
    return params, pd.DataFrame(evals)


def reforecast(H_today, H_hist, S, day, day_forecast, cutoff, params, staff_plan=None):
    """H_today: today's hourly rows so far (hour_opened, checks, net_sales).
    day_forecast: {"net_sales": x, "checks": y}. staff_plan: optional Series of planned staff by business hour.
    Returns an hourly table for the rest of the day plus a summary dict."""
    open_days = set(S.index[S.status.eq("open")])
    out = {}
    for m, f in day_forecast.items():
        X = hourly_matrix(H_hist, m)
        sh = usual_shares(X, day, open_days)
        done = H_today.assign(bh=H_today.hour_opened.map(_biz_hour)).query("bh < @cutoff")[m].sum()
        s_done = sh.loc[:cutoff - 1].sum()
        pace = done / (f * s_done) if f > 0 and s_done > 0 else 1.0
        cands = [k for k in params if k[0] == m]
        beta = params.get((m, cutoff), params[min(cands, key=lambda k: abs(k[1] - cutoff))] if cands else 0.0)
        if abs(np.log(max(pace, 1e-9))) <= np.log(1 + TRIGGER):
            beta = 0.0        # day is on plan: keep the original forecast
        rest_plan = f * (1 - s_done)
        rest_new = rest_plan * pace ** beta
        hrs = sh.loc[cutoff:]
        plan_h = f * hrs; new_h = plan_h / max(plan_h.sum(), 1e-9) * rest_new
        out[m] = dict(done=done, pace=pace, beta=beta, rest_plan=rest_plan, rest_updated=rest_new,
                      day_updated=done + rest_new, hourly_plan=plan_h, hourly_updated=new_h)
    T = pd.DataFrame({"hour": [h % 24 for h in out["checks"]["hourly_plan"].index],
                      "checks_plan": out["checks"]["hourly_plan"].values, "checks_updated": out["checks"]["hourly_updated"].values,
                      "sales_plan": out["net_sales"]["hourly_plan"].values, "sales_updated": out["net_sales"]["hourly_updated"].values})
    if staff_plan is not None:
        sp = staff_plan.reindex(out["checks"]["hourly_plan"].index).fillna(0).values
        ratio = np.where(T.checks_plan > 0.5, T.checks_updated / T.checks_plan, 1.0)
        T["staff_plan"] = sp
        T["staff_suggested"] = sp * ratio
    summary = {m: {k: (float(v) if np.isscalar(v) else None) for k, v in d.items() if np.isscalar(v)} for m, d in out.items()}
    return T[T[["checks_plan", "checks_updated"]].sum(axis=1) > 0.05], summary
