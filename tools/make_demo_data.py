"""Make the made-up demo restaurant's data (demo/data/*.csv).

Maple Street Sandwich Co. does not exist. Its sales level, weekday shape, seasons, growth, holiday dips and noise are invented here.
Only the weather is real (Columbus, OH, from Open-Meteo, saved in demo/weather/), so rainy and snowy days dip the way they would
for a real counter-service restaurant and the model has something true to find.

  python tools/make_demo_data.py            # rewrites demo/data/ (same output every time: fixed random seed)
"""
import os

import holidays
import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "demo")
START, END = pd.Timestamp("2024-12-01"), pd.Timestamp("2026-12-01")
HOURS = {7: .04, 8: .07, 9: .06, 10: .07, 11: .14, 12: .19, 13: .14, 14: .07, 15: .05, 16: .05, 17: .06, 18: .04, 19: .02}
WEEKDAY = np.array([0.92, 0.95, 1.0, 1.03, 1.18, 1.30, 0.80])     # Monday .. Sunday
JOBS = {"Cook": 0.30, "Cashier": 0.35, "Prep": 0.20}


def main():
    rng = np.random.default_rng(20261202)
    W = pd.read_csv(os.path.join(DEMO, "weather", "weather_obs_demo.csv"), index_col=0, parse_dates=True)
    W = W.reindex(pd.date_range(START, END)).ffill().fillna(0)
    sd = pd.read_csv(os.path.join(DEMO, "special_dates.csv"))
    no_school = set()
    for _, r in sd[sd.label == "no_school"].iterrows():
        no_school.update(pd.date_range(r.date, r.end_date if isinstance(r.end_date, str) else r.date))
    us = holidays.US(years=range(START.year, END.year + 1), subdiv="OH")
    hs = np.array(list(HOURS.values())); hs = hs / hs.sum()
    daily, hourly, labor = [], [], []
    for d in pd.date_range(START, END):
        name = us.get(d)
        if name and ("Thanksgiving" in name or "Christmas" in name):
            continue                                                    # closed
        t = (d - START).days
        m = 3400.0 * (1 + 0.06 * t / 365) * (1 + 0.12 * np.sin(2 * np.pi * (d.day_of_year - 100) / 365.25)) * WEEKDAY[d.day_of_week]
        w = W.loc[d]
        m *= 1 - min(0.25, 0.02 * w.biz_precip_mm) - min(0.40, 0.07 * w.biz_snow_cm)
        m *= 1.06 if 18 <= w.temperature_2m_max <= 27 else (0.93 if w.temperature_2m_max >= 32 or w.temperature_2m_max <= -5 else 1.0)
        if name and d.day_of_week < 5:
            m *= 0.75
        prev = us.get(d - pd.Timedelta(days=1))
        if prev and "Thanksgiving" in prev:
            m *= 0.70
        if d in no_school and d.day_of_week < 5:
            m *= 1.12
        if d.month == 12 and 15 <= d.day <= 23:
            m *= 1.10
        if d.month == 12 and d.day == 24:
            m *= 0.6
        cents = int(round(max(300.0, m * rng.lognormal(0, 0.055)) * 100))
        checks = int(round(cents / 100 / (14.5 * (1 + 0.03 * t / 365) * rng.normal(1, 0.03))))
        daily.append(dict(date=d.date(), net_sales=cents / 100, checks=checks))
        split = rng.dirichlet(hs * 400)
        hc = np.floor(cents * split).astype(int); hc[5] += cents - hc.sum()
        hk = np.floor(checks * split).astype(int); hk[5] += checks - hk.sum()
        for h, c, k in zip(HOURS, hc, hk):
            hourly.append(dict(date=d.date(), hour=h, net_sales=c / 100, checks=int(k)))
        for job, share in JOBS.items():
            total = max(6.0, cents / 100 / 95 * share / 0.85 * rng.normal(1, 0.06))
            for h, f in zip(HOURS, split):
                labor.append(dict(date=d.date(), hour=h, job=job, hours=round(total * (0.5 / len(HOURS) + 0.5 * f), 2)))
    out = os.path.join(DEMO, "data"); os.makedirs(out, exist_ok=True)
    pd.DataFrame(daily).to_csv(os.path.join(out, "daily_sales.csv"), index=False)
    pd.DataFrame(hourly).to_csv(os.path.join(out, "hourly_sales.csv"), index=False)
    pd.DataFrame(labor).to_csv(os.path.join(out, "labor_hours.csv"), index=False)
    print(f"{len(daily)} days written to {out}")


if __name__ == "__main__":
    main()
