"""Labor hours by job from forecast checks, an hourly on-the-clock profile, and labor dollars.

The labor model describes how the restaurant HAS staffed for a given volume (weekday + checks,
fit on the trailing 12 months). It is a scheduling starting point, not an optimal staffing rule.
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

JOBS = ["Cook", "Cashier", "Server", "Host", "Manager", "Other"]


def _X(dates, checks):
    D = pd.get_dummies(pd.Categorical(pd.DatetimeIndex(dates).day_of_week, categories=range(7))).astype(float).values
    return np.c_[D, np.asarray(checks, float)]


def fit_labor(LJ, S, end, days=365):
    ok = S.checks.notna()
    idx = [d for d in LJ.index if end - pd.Timedelta(days=days) < d <= end and ok.get(d, False)]
    X = _X(idx, S.checks[idx])
    jobs = [j for j in JOBS if j in LJ.columns]
    return {j: LinearRegression(fit_intercept=False).fit(X, LJ.loc[idx, j]) for j in jobs}


def predict_labor(models, dates, checks):
    X = _X(dates, checks)
    P = pd.DataFrame({j: np.clip(m.predict(X), 0, None) for j, m in models.items()}, index=pd.DatetimeIndex(dates))
    P[np.asarray(checks) == 0] = 0
    return P


def hourly_profiles(LH, H, end, closed, weeks=12):
    w0 = end - pd.Timedelta(weeks=weeks)
    lh = LH[(LH.business_date > w0) & (LH.business_date <= end) & ~LH.business_date.isin(closed)].copy()
    lh["dow"] = lh.business_date.dt.day_of_week
    js = lh.groupby(["dow", "grp", "local_hour"]).staff_hours_on_clock.sum()
    js = js / js.groupby(level=[0, 1]).transform("sum")
    hh = H[(H.business_date > w0) & (H.business_date <= end) & ~H.business_date.isin(closed)].copy()
    hh["dow"] = hh.business_date.dt.day_of_week
    cs = hh.groupby(["dow", "hour_opened"]).checks.sum()
    ss = hh.groupby(["dow", "hour_opened"]).net_sales.sum()
    cs = cs / cs.groupby(level=0).transform("sum"); ss = ss / ss.groupby(level=0).transform("sum")
    return js, cs, ss


def hourly_plan(LF, fc, js, cs, ss):
    rows = []
    for d in LF.index:
        if fc.at[d, "checks"] <= 0:
            continue
        dw = d.day_of_week
        for j in LF.columns:
            if LF.at[d, j] <= 0 or (dw, j) not in js.index.droplevel(2):
                continue
            for hr, share in js.xs((dw, j), level=[0, 1]).items():
                rows.append((d, hr, j, LF.at[d, j] * share))
    P = pd.DataFrame(rows, columns=["date", "hour", "job", "staff"]).pivot_table(
        index=["date", "hour"], columns="job", values="staff", aggfunc="sum").fillna(0)
    P["total_staff"] = P.sum(axis=1)
    C = pd.DataFrame([(d, h, fc.at[d, "checks"] * v, fc.at[d, "net_sales"] * ss.get((d.day_of_week, h), 0))
                      for d in fc.index if fc.at[d, "checks"] > 0 for h, v in cs.xs(d.day_of_week).items()],
                     columns=["date", "hour", "checks", "net_sales"]).set_index(["date", "hour"])
    return P.join(C, how="outer").fillna(0)


def labor_dollars(hours, cfg):
    out = pd.DataFrame(index=hours.index)
    if cfg.avg_hourly_wage is None:
        return out
    out["wage_dollars"] = hours * cfg.avg_hourly_wage
    if cfg.burden_multiplier:
        out["loaded_labor_dollars_est"] = out.wage_dollars * cfg.burden_multiplier
    return out
