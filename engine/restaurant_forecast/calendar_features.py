"""Calendar, holiday and key-retail-day features (computed, never hard-coded dates)."""
import holidays
import numpy as np
import pandas as pd
from dateutil.easter import easter


def nth_weekday(y, m, wd, n):
    d = pd.Timestamp(y, m, 1)
    d += pd.Timedelta(days=(wd - d.day_of_week) % 7)
    return d + pd.Timedelta(weeks=n - 1)


def holiday_calendar(cfg, years):
    us = holidays.US(subdiv=cfg.holiday_subdiv, years=years)
    return {pd.Timestamp(d): n.replace("Inauguration Day; ", "") for d, n in us.items()}


def special_days(years):
    s = {}
    for y in years:
        s[pd.Timestamp(easter(y))] = "Easter"
        s[nth_weekday(y, 5, 6, 2)] = "MothersDay"
        s[nth_weekday(y, 6, 6, 3)] = "FathersDay"
        s[pd.Timestamp(y, 10, 31)] = "Halloween"
        s[pd.Timestamp(y, 12, 24)] = "ChristmasEve"
        s[pd.Timestamp(y, 12, 31)] = "NYE"
        s[nth_weekday(y, 11, 3, 4) + pd.Timedelta(days=1)] = "BlackFriday"
    return s


def thanksgiving(y):
    return nth_weekday(y, 11, 3, 4)


def calendar_features(idx, cfg):
    years = range(idx.min().year - 1, idx.max().year + 2)
    hol = holiday_calendar(cfg, years)
    spec = special_days(years)
    X = pd.DataFrame(index=idx)
    X["dow"] = idx.day_of_week
    doy = idx.day_of_year
    for k in (1, 2, 3):
        X[f"s{k}"] = np.sin(2 * np.pi * k * doy / 365.25)
        X[f"c{k}"] = np.cos(2 * np.pi * k * doy / 365.25)
    X["fed_hol"] = [int(d in hol) for d in idx]
    X["fed_hol_nm"] = pd.Categorical([hol.get(d, "") for d in idx])
    X["pre_hol"] = [int(d + pd.Timedelta(days=1) in hol) for d in idx]
    X["post_hol"] = [int(d - pd.Timedelta(days=1) in hol) for d in idx]
    X["special"] = pd.Categorical([spec.get(d, "") for d in idx])
    xmas = pd.to_datetime([f"{y}-12-25" for y in idx.year])
    X["days_to_xmas"] = np.clip((xmas - idx).days, -10, 30)
    X["xmas_week"] = (((idx.month == 12) & (idx.day >= 26)) | ((idx.month == 1) & (idx.day <= 2))).astype(int)
    tg = pd.to_datetime([thanksgiving(y) for y in idx.year])
    off = (idx - tg).days
    X["thx_near"] = (np.abs(off) <= 7).astype(int)
    X["thx_wk"] = np.where(np.abs(off) <= 7, off, 0)
    X.attrs["holidays"] = hol
    return X


def known_closures(idx, cfg):
    """Future dates the restaurant is normally closed (forecast = 0)."""
    hol = holiday_calendar(cfg, range(idx.min().year, idx.max().year + 1))
    names = set(cfg.closed_holidays)
    out = [d for d in idx if hol.get(d, "") in names]
    if "Christmas Eve" in names:
        out += [d for d in idx if d.month == 12 and d.day == 24]
    return set(out)
