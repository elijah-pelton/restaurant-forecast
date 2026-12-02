"""Special dates: local things that move sales (school days off, early dismissals, festivals, game days).

One CSV, one row per date or date range:

    date,end_date,label,note
    2025-10-13,,no_school,Columbus Day - schools closed
    2025-12-22,2026-01-02,no_school,Winter break
    2025-09-17,,early_release,Schools dismiss at 12:30
    2025-07-12,2025-07-13,festival,Street fair

Each distinct label becomes one yes/no input for the model. A "no_school" label also adds "school_day_off_weekday"
(no school on a Monday to Friday), which is where the effect usually shows. Labels are free text; keep them short.
Missing file -> no special-date inputs. The backtest decides whether they help (see pipeline.run, use_events).
"""
import os
import re

import pandas as pd


def _read(p):
    if not p or not os.path.exists(p):
        return None
    df = pd.read_csv(p)
    df.columns = [c.strip().lower() for c in df.columns]
    return df


def _key(label):
    k = re.sub(r"[^a-z0-9]+", "_", str(label).strip().lower()).strip("_")
    return k or None


def special_date_features(p, idx):
    """DataFrame indexed by idx with one 0/1 column per label in the special-dates file."""
    df = _read(p); X = pd.DataFrame(index=idx)
    if df is None or "date" not in df or "label" not in df:
        return X
    days = {}
    for _, r in df.iterrows():
        d0 = pd.to_datetime(r["date"], errors="coerce")
        k = _key(r["label"])
        if pd.isna(d0) or not k:
            continue
        d1 = pd.to_datetime(r.get("end_date"), errors="coerce") if "end_date" in df else pd.NaT
        d1 = d0 if pd.isna(d1) or d1 < d0 else d1
        days.setdefault(k, set()).update(pd.date_range(d0, d1))
    for k in sorted(days):
        X[k] = idx.isin(list(days[k])).astype(int)
    if "no_school" in X:
        X["school_day_off_weekday"] = (X.no_school.astype(bool) & (idx.day_of_week < 5)).astype(int)
    return X


def last_special_date(p):
    """Latest date covered by the special-dates file (used to warn when the calendar runs out), or None."""
    df = _read(p)
    if df is None or "date" not in df:
        return None
    ends = pd.to_datetime(df.get("end_date", df["date"]), errors="coerce").fillna(pd.to_datetime(df["date"], errors="coerce"))
    return ends.max()


def event_features(cfg, idx, city_groups=None):
    X = special_date_features(getattr(cfg, "special_dates_csv", None), idx)
    return X.loc[:, X.sum() > 0] if len(X.columns) else X
