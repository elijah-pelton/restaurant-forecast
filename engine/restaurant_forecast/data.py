"""Load POS data into tidy tables.

Two layouts are accepted (zip, folder or single CSV):

1. Simple CSV (any POS): one file with columns  date, net_sales, checks  (one row per business day). Optional extra files in the
   same folder or zip: an hourly file (date, hour, net_sales, checks) and a labor file (date, job, hours). See demo/README.md.
2. Engine layout: CSV files whose names contain Daily-Sales, Hourly-Sales, Labor-Hours-Daily, Labor-Hours-Hourly and optionally
   Item-Daily, with the column names in quality.REQUIRED. This is the layout the engine was first built on (a Toast data pull).

Only daily sales and checks are required. Hourly data adds dayparts; labor data adds labor hours.
"""
import glob
import os
import tempfile
import zipfile

import numpy as np
import pandas as pd

PATTERNS = {"daily": "*Daily-Sales*.csv"}
OPTIONAL = {"hourly": "*Hourly-Sales*.csv", "labor_daily": "*Labor-Hours-Daily*.csv",
            "labor_hourly": "*Labor-Hours-Hourly*.csv", "items": "*Item-Daily*.csv"}
CHANNELS = ["in_store", "online", "third_party"]
# daypart -> (first hour, last hour) on the business-date clock; hours 0-3 belong to the late/dinner part
DAYPARTS = {"breakfast": (4, 10), "lunch": (11, 14), "afternoon": (15, 16), "dinner": (17, 27)}


def _resolve(path):
    if os.path.isfile(path) and path.lower().endswith(".csv"):
        return path
    if os.path.isdir(path):
        return path
    if zipfile.is_zipfile(path):
        d = tempfile.mkdtemp(prefix="toast_")
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            if bad:
                raise ValueError(f"corrupt member in export zip: {bad}")
            z.extractall(d)
        return d
    raise FileNotFoundError(path)


def load_toast_export(path, as_of=None):
    """as_of: optional date — drop everything after it (re-run the model 'as if' on that day)."""
    root = _resolve(path)
    simple = _find_simple(root)
    if simple is not None:
        out = simple
    else:
        out = _load_engine_layout(root, path)
    for k in out:
        for c in ("business_date", "local_date"):
            if c in out[k]:
                out[k][c] = pd.to_datetime(out[k][c])
    if as_of is not None:
        a = pd.Timestamp(as_of)
        out = {k: v[v.business_date <= a].copy() for k, v in out.items()}
    return out


load_export = load_toast_export


def _csvs(root):
    if os.path.isfile(root):
        return [root]
    return sorted(glob.glob(os.path.join(root, "**", "*.csv"), recursive=True))


SYNONYMS = {   # common POS export headings -> the simple layout's names (first match wins)
    "date": ["date", "business date", "business_date", "day", "sales date"],
    "net_sales": ["net_sales", "net sales", "netsales", "net amount", "sales", "total net sales"],
    "checks": ["checks", "check count", "checks count", "orders", "order count", "total orders", "guests", "guest count",
               "covers", "transactions", "tickets"],
    "hour": ["hour", "hour of day", "hour_opened"],
    "job": ["job", "job title", "position", "role"],
    "hours": ["hours", "labor hours", "total hours", "hours worked"],
}


def _norm(c):
    return " ".join(str(c).strip().lower().replace("_", " ").split())


def _rename(cols):
    """Map a file's headings to the simple layout's names; returns {original: new}."""
    out, taken = {}, set()
    normed = {c: _norm(c) for c in cols}
    for target, names in SYNONYMS.items():
        for n in names:
            hit = [c for c, nc in normed.items() if nc == _norm(n) and c not in out]
            if hit and target not in taken:
                out[hit[0]] = target; taken.add(target)
                break
    return out


def _money(s):
    if not pd.api.types.is_numeric_dtype(s):
        s = s.astype(str).str.replace(r"[$,\s]", "", regex=True).replace({"": None, "nan": None})
    return pd.to_numeric(s, errors="coerce")


def _cols(p):
    try:
        cols = list(pd.read_csv(p, nrows=0).columns)
    except Exception:
        return []
    m = _rename(cols)
    return [m.get(c, c.strip().lower()) for c in cols]


def _find_simple(root):
    """Simple layout: a CSV with date + net_sales + checks columns (and no business_date column)."""
    files = {p: _cols(p) for p in _csvs(root)}
    daily = [p for p, c in files.items() if {"date", "net_sales", "checks"} <= set(c) and "hour" not in c]
    if not daily:
        return None
    def rd(p):
        df = pd.read_csv(p)
        df = df.rename(columns=_rename(df.columns)).rename(columns=lambda c: c.strip().lower())
        for c in ("net_sales", "checks", "hours"):
            if c in df:
                df[c] = _money(df[c])
        if "date" in df:
            df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
            df = df[df["date"].notna()]
        return df
    D = rd(daily[0]).rename(columns={"date": "business_date"})
    out = {"daily": D}
    hourly = [p for p, c in files.items() if {"date", "hour", "net_sales", "checks"} <= set(c)]
    if hourly:
        out["hourly"] = rd(hourly[0]).rename(columns={"date": "business_date", "hour": "hour_opened"})
    labor = [p for p, c in files.items() if {"date", "job", "hours"} <= set(c)]
    if labor:
        L = rd(labor[0]).rename(columns={"date": "business_date", "hours": "total_hours"})
        if "hour" in L:
            out["labor_hourly"] = L.rename(columns={"hour": "local_hour", "total_hours": "staff_hours_on_clock"})
            out["labor_daily"] = L.groupby(["business_date", "job"], as_index=False).total_hours.sum()
        else:
            out["labor_daily"] = L
    return out


def _load_engine_layout(root, path):
    out = {}
    for k, pat in {**PATTERNS, **OPTIONAL}.items():
        hits = glob.glob(os.path.join(root, "**", pat), recursive=True)
        if not hits:
            if k in OPTIONAL:
                continue
            raise FileNotFoundError(f"no file matching {pat} in {path}")
        out[k] = pd.read_csv(hits[0])
    return out


def daypart_of(hour):
    h = hour + 24 if hour < 4 else hour
    for name, (a, b) in DAYPARTS.items():
        if a <= h <= b:
            return name
    return "dinner"


def build_series(raw, S):
    """All forecastable daily series on S's calendar: totals, channels and dayparts (sales + checks).
    Closed / partial days are NaN, exactly like the totals."""
    d = raw["daily"].set_index("business_date")
    X = pd.DataFrame(index=S.index)
    X["net_sales"] = S.net_sales
    X["checks"] = S.checks
    for ch in CHANNELS:
        for m in ("net_sales", "checks"):
            col = f"{ch}_{m}"
            if col in d:
                X[f"channel:{ch}:{m}"] = d[col].reindex(S.index)
    if "hourly" in raw:
        H = raw["hourly"].copy()
        H["dp"] = H.hour_opened.map(daypart_of)
        P = H.pivot_table(index="business_date", columns="dp", values=["net_sales", "checks"], aggfunc="sum")
        for m in ("net_sales", "checks"):
            for dp in DAYPARTS:
                if (m, dp) in P:
                    X[f"daypart:{dp}:{m}"] = P[(m, dp)].reindex(d.index).fillna(0).reindex(S.index)
    X.loc[~S.status.eq("open")] = np.nan
    return X


def build_daily(raw, cfg, calendar_end):
    """One row per calendar day: net_sales, checks (NaN on closed/partial days) and flags."""
    d = raw["daily"].set_index("business_date")[["net_sales", "checks"]]
    start, last = d.index.min(), d.index.max()
    cal = pd.date_range(start, calendar_end)
    S = d.reindex(cal)
    no_row = S.net_sales.isna() & (S.index <= last)
    extra = S.index.isin(pd.to_datetime(cfg.extra_closed_dates))
    partial = S.index.isin(pd.to_datetime(list(cfg.partial_days)))
    S["status"] = np.where(S.index > last, "future",
                  np.where(no_row | extra, "closed", np.where(partial, "partial", "open")))
    S.loc[S.status.isin(["closed", "partial"]), ["net_sales", "checks"]] = np.nan
    S.attrs["last_date"] = last
    return S


def build_labor(raw, cfg):
    """(jobs x days hours, hourly labor rows); (None, None) when no labor data was supplied."""
    if "labor_daily" not in raw:
        return None, None
    L = raw["labor_daily"]
    L = L[~L.job.isin(cfg.labor_exclude_jobs)].copy()
    L["grp"] = L.job.where(~L.job.isin(cfg.labor_other_jobs), "Other")
    LJ = L.pivot_table(index="business_date", columns="grp", values="total_hours", aggfunc="sum").fillna(0)
    LH = raw.get("labor_hourly")
    if LH is None:
        return LJ, None
    LH = LH[~LH.job.isin(cfg.labor_exclude_jobs)].copy()
    LH["grp"] = LH.job.where(~LH.job.isin(cfg.labor_other_jobs), "Other")
    return LJ, LH
