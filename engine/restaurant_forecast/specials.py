"""Special-day handling: blend the model with how the same special day went in past years.

For a target day t forecast from origin o (h = t - o), with k0 = max(2, ceil(h/7)):
  base(t)   = mean of the same weekday k0..k0+3 weeks before t        (all known at o)
  ratio(d)  = y(d) / base(d) for each PAST occurrence d of the same special-day key (d <= o, >200 days earlier)
  history   = mean(ratio) x base(t)
  forecast  = (1 - w) x model + w x history                            only for the day types in BLEND_TYPES
In the Lazy Mike's 2025-26 backtest, blending helped Thanksgiving week, the named special days and the Saturday before a Monday holiday
(and slightly Dec 20-31); it hurt on the holidays themselves and the days right before/after, so those are left to the model.
"""
import re

import numpy as np
import pandas as pd

from .calendar_features import holiday_calendar, special_days, thanksgiving

BLEND_TYPES = ("thx", "sp", "pre2", "xmas12")
WEIGHT = 0.5
_SKIP_HOL = ("Thanksgiving Day", "Christmas Day")


class SpecialDays:
    def __init__(self, cfg, years):
        self.hol = holiday_calendar(cfg, years)
        self.spec = special_days(years)

    def keys(self, d):
        k = []
        off = (d - thanksgiving(d.year)).days
        if -2 <= off <= 6:
            k.append(f"thx{off:+d}")
        if (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 2):
            k.append(f"xmas{d.month:02d}-{d.day:02d}")
        if d in self.spec:
            k.append("sp:" + self.spec[d])
        for dd, lab in [(0, "hol:"), (1, "pre1:"), (2, "pre2:"), (-1, "post1:")]:
            n = self.hol.get(d + pd.Timedelta(days=dd))
            if n and n not in _SKIP_HOL:
                k.append(lab + n)
        return k

    @staticmethod
    def ktype(k):
        return re.match(r"^([a-z]+\d*)", k).group(1)


def _base(y, d, k0):
    v = [y.get(d - pd.Timedelta(days=7 * i), np.nan) for i in range(k0, k0 + 4)]
    v = [x for x in v if pd.notna(x)]
    return np.mean(v) if v else np.nan


def blend(rows, y, sd, pred_col="model", w=WEIGHT, types=BLEND_TYPES):
    """rows: frame with origin, date, h and a prediction column. Returns (new predictions, applied flag)."""
    occ = {}
    for d in y.dropna().index:
        for k in sd.keys(d):
            if sd.ktype(k) in types:
                occ.setdefault(k, []).append(d)
    out = rows[pred_col].astype(float).values.copy()
    applied = np.zeros(len(rows), bool)
    for i, (o, t, h) in enumerate(zip(rows.origin, rows.date, rows.h)):
        ks = [k for k in sd.keys(t) if sd.ktype(k) in types]
        if not ks or not np.isfinite(out[i]) or out[i] <= 0:
            continue
        k0 = max(2, int(np.ceil(h / 7)))
        bt = _base(y, t, k0)
        rat = []
        for k in ks:
            for d in occ.get(k, []):
                if d <= o and d < t - pd.Timedelta(days=200):
                    b = _base(y, d, k0)
                    if np.isfinite(b) and b > 0:
                        rat.append(y[d] / b)
        if rat and np.isfinite(bt):
            out[i] = (1 - w) * out[i] + w * np.mean(rat) * bt
            applied[i] = True
    return out, applied
