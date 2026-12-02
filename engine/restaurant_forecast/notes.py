"""Manager notes / overrides.

A plain CSV the managers maintain. Columns:
  date, end_date (optional), type, sales_impact_pct, sales_impact_dollars, checks_impact, exclude_from_training, note
type:
  closed       -> past: not learned from;  future: forecast 0
  early_close  -> past: not learned from;  future: apply sales_impact_pct if given (else flag only)
  catering     -> past: not learned from unless exclude_from_training = no;  future: add sales_impact_dollars / checks_impact
  event | promo | other -> future: apply sales_impact_pct / dollars if given; past: excluded only if exclude_from_training = yes
Nothing is guessed: a note without an impact number only flags the day.
"""
import os

import numpy as np
import pandas as pd

COLUMNS = ["date", "end_date", "type", "sales_impact_pct", "sales_impact_dollars", "checks_impact",
           "exclude_from_training", "note"]


def template(path):
    if not os.path.exists(path):
        pd.DataFrame(columns=COLUMNS).to_csv(path, index=False)
    return path


def load_notes(path):
    if not path or not os.path.exists(path):
        return pd.DataFrame(columns=COLUMNS + ["day"])
    N = pd.read_csv(path)
    for c in COLUMNS:
        if c not in N:
            N[c] = np.nan
    rows = []
    for _, r in N.iterrows():
        d0 = pd.to_datetime(r.date, errors="coerce")
        if pd.isna(d0):
            continue
        d1 = pd.to_datetime(r.end_date, errors="coerce")
        d1 = d0 if pd.isna(d1) or d1 < d0 else d1
        for d in pd.date_range(d0, d1):
            rr = r.to_dict(); rr["day"] = d; rows.append(rr)
    out = pd.DataFrame(rows) if rows else pd.DataFrame(columns=COLUMNS + ["day"])
    out["type"] = out["type"].astype(str).str.strip().str.lower()
    return out


def training_exclusions(N, last):
    """Past days that should not be learned from, with the reason."""
    out = {}
    for _, r in N[N.day <= last].iterrows():
        ex = str(r.exclude_from_training).strip().lower()
        if r.type in ("closed", "early_close") or (r.type == "catering" and ex != "no") or ex == "yes":
            out[r.day] = f"note: {r.type}"
    return out


def apply_overrides(fc, N, last):
    """Adjust future forecast rows in place; returns the list of applied overrides."""
    applied = []
    fc["override"] = ""
    for _, r in N[N.day > last].iterrows():
        d = r.day
        if d not in fc.index:
            continue
        desc = f"{r.type}: {r.note if isinstance(r.note, str) else ''}".strip()
        if r.type == "closed":
            for c in [c for c in fc.columns if c.startswith(("net_sales", "checks"))]:
                fc.at[d, c] = 0
            fc.at[d, "closed"] = True
        else:
            pct = pd.to_numeric(r.sales_impact_pct, errors="coerce")
            usd = pd.to_numeric(r.sales_impact_dollars, errors="coerce")
            chk = pd.to_numeric(r.checks_impact, errors="coerce")
            if pd.notna(pct):
                for c in ["net_sales", "net_sales_low80", "net_sales_high80", "checks", "checks_low80", "checks_high80"]:
                    fc.at[d, c] *= 1 + pct / 100
                desc += f" ({pct:+.0f}%)"
            if pd.notna(usd):
                for c in ["net_sales", "net_sales_low80", "net_sales_high80"]:
                    fc.at[d, c] += usd
                desc += f" (+${usd:,.0f})"
            if pd.notna(chk):
                for c in ["checks", "checks_low80", "checks_high80"]:
                    fc.at[d, c] += chk
        fc.at[d, "override"] = (fc.at[d, "override"] + "; " if fc.at[d, "override"] else "") + desc
        applied.append(dict(date=str(d.date()), type=r.type, detail=desc))
    return applied
