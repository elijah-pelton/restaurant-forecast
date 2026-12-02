"""Data-quality gate, run on every data pull before anything is trained.

FAIL (stop the run, keep yesterday's published forecast): broken structure or numbers that don't tie out.
WARN (run, but flag in the manifest/dashboard): things a manager should look at.
These are the checks used to verify the first Lazy Mike's Toast export by hand.
"""
import numpy as np
import pandas as pd

REQUIRED = {"daily": ["business_date", "checks", "net_sales"]}
OPTIONAL_COLS = {
    "hourly": ["business_date", "hour_opened", "checks", "net_sales"],
    "labor_daily": ["business_date", "job", "total_hours"],
    "labor_hourly": ["business_date", "local_hour", "job", "staff_hours_on_clock"],
}
CHANNEL_COLS = ["in_store_checks", "in_store_net_sales", "online_checks", "online_net_sales", "third_party_checks", "third_party_net_sales"]


class DataQualityError(RuntimeError):
    def __init__(self, report):
        self.report = report
        super().__init__("data-quality gate failed: " + "; ".join(r["check"] + ": " + r["detail"] for r in report if r["level"] == "FAIL"))


def check(raw, cfg, today=None, tol_money=0.05):
    rep = []
    add = lambda level, name, detail: rep.append(dict(level=level, check=name, detail=detail))
    for k, cols in REQUIRED.items():
        if k not in raw:
            add("FAIL", "missing table", k); continue
        miss = [c for c in cols if c not in raw[k].columns]
        if miss:
            add("FAIL", f"{k} columns", "missing " + ", ".join(miss))
    for k, cols in OPTIONAL_COLS.items():
        if k in raw:
            miss = [c for c in cols if c not in raw[k].columns]
            if miss:
                add("FAIL", f"{k} columns", "missing " + ", ".join(miss))
    if any(r["level"] == "FAIL" for r in rep):
        return rep
    D = raw["daily"].copy(); H = raw.get("hourly")
    if D.business_date.duplicated().any():
        add("FAIL", "duplicate days", f"{int(D.business_date.duplicated().sum())} duplicated business dates in daily")
    num = D.select_dtypes("number")
    if (num < 0).any().any():
        add("FAIL", "negative values", ", ".join(num.columns[(num < 0).any()]))
    has_ch = all(c in D for c in CHANNEL_COLS)
    ch_s = 0 * D.net_sales if not has_ch else D.in_store_net_sales + D.online_net_sales + D.third_party_net_sales - D.net_sales
    if (ch_s.abs() > tol_money).any():
        add("FAIL", "channels vs total", f"{int((ch_s.abs() > tol_money).sum())} days where channel sales don't add up to net sales")
    ch_c = 0 * D.checks if not has_ch else D.in_store_checks + D.online_checks + D.third_party_checks - D.checks
    if (ch_c != 0).any():
        add("FAIL", "channel checks vs total", f"{int((ch_c != 0).sum())} days")
    if {"gross_sales", "discounts"} <= set(D) and ((D.gross_sales - D.net_sales - D.discounts).abs() > tol_money).any():
        add("WARN", "gross - net - discounts", "does not tie out on some days")
    bad = pd.Series(dtype=bool)
    if H is not None:
        hh = H.groupby("business_date")[["checks", "net_sales"]].sum()
        j = D.set_index("business_date")[["checks", "net_sales"]].join(hh.add_suffix("_h"), how="outer")
        bad = (j.net_sales - j.net_sales_h).abs() > tol_money
    if bad.sum() > 0:
        lvl = "FAIL" if bad.sum() > 3 else "WARN"
        add(lvl, "hourly vs daily sales", f"{int(bad.sum())} days differ (e.g. {', '.join(str(d.date()) for d in j.index[bad][:3])})")
    if "items" in raw:
        it = raw["items"].groupby("business_date").net_sales.sum()
        d2 = (D.set_index("business_date").net_sales - it).abs()
        if (d2 > max(tol_money, 1.0)).sum() > 3:
            add("WARN", "items vs daily sales", f"{int((d2 > 1).sum())} days differ by > $1")
    # missing days that are not known closures
    last = D.business_date.max()
    cal = pd.date_range(D.business_date.min(), last)
    gaps = cal.difference(D.business_date)
    known = set(pd.to_datetime(cfg.extra_closed_dates)) | set(pd.to_datetime(list(cfg.partial_days)))
    hol_like = {d for d in gaps if (d.month, d.day) in {(12, 25), (12, 24), (7, 4), (1, 1)} or (d.month == 11 and d.day_of_week == 3 and 22 <= d.day <= 28)}
    unexplained = [d for d in gaps if d not in known and d not in hol_like]
    recent = [d for d in unexplained if d > last - pd.Timedelta(days=60)]
    if recent:
        add("WARN", "unexplained missing days", ", ".join(str(d.date()) for d in recent) + " — closed? add a manager note")
    # sudden level change in the newest days (possible partial export / POS outage)
    s = D.set_index("business_date").net_sales.reindex(cal)
    dow_med = s.groupby(s.index.day_of_week).apply(lambda x: x.iloc[-9:-1].median())
    for d in cal[-3:]:
        if pd.notna(s.get(d)) and s[d] < 0.35 * dow_med[d.day_of_week]:
            add("WARN", "very low recent day", f"{d.date()}: ${s[d]:,.0f} vs typical ${dow_med[d.day_of_week]:,.0f} — partial day or outage? add a note")
    if today is not None and (pd.Timestamp(today) - last).days > 3:
        add("WARN", "stale data", f"last sales date {last.date()}")
    return rep


def gate(raw, cfg, today=None):
    rep = check(raw, cfg, today)
    if any(r["level"] == "FAIL" for r in rep):
        raise DataQualityError(rep)
    return rep


def describe(raw, today=None):
    """Plain facts about an upload, for a data-check screen: history length, $0 days, missing days, optional parts."""
    D = raw["daily"].sort_values("business_date")
    d0, d1 = D.business_date.min(), D.business_date.max()
    span = int((d1 - d0).days) + 1
    zero = D[(D.net_sales.fillna(0) <= 0)].business_date
    gaps = pd.date_range(d0, d1).difference(D.business_date)
    out = dict(first=str(d0.date()), last=str(d1.date()), days=span, months=round(span / 30.44, 1), rows=int(len(D)),
               zero_days=[str(d.date()) for d in zero], missing_days=len(gaps),
               has_hourly="hourly" in raw, has_labor="labor_daily" in raw)
    if today is not None:
        out["days_old"] = int((pd.Timestamp(today) - d1).days)
    return out
