"""Retrain from scratch and forecast from a restaurant's POS data.

  python -m restaurant_forecast.cli --settings demo/settings.json --data demo/data --out out/ [options]

--data takes a simple CSV (date, net_sales, checks), a folder or zip with optional hourly/labor files, or the engine layout
(see data.py). Options: --as-of (re-run as of a past date), --horizon, --mode quick|full, --no-breakdowns, --no-items,
--notes (manager notes / what-if overrides CSV), --wage / --burden (labor dollars, shown only in local outputs).
"""
import argparse
import dataclasses

from .config import load_settings
from .model import MODEL_PRESETS
from .pipeline import run


def main():
    ap = argparse.ArgumentParser(description="Retrain from scratch and forecast from a restaurant's POS data.")
    ap.add_argument("--settings", required=True, help="the restaurant's settings file (JSON); see demo/settings.json")
    ap.add_argument("--data", required=True, help="simple CSV, or a folder / .zip of CSVs (see data.py)")
    ap.add_argument("--out", default="out")
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--notes", default=None, help="manager notes / overrides CSV (default: the settings file's notes_csv)")
    ap.add_argument("--as-of", default=None, help="YYYY-MM-DD: ignore data after this date (what-if / audit)")
    ap.add_argument("--horizon", type=int, default=None)
    ap.add_argument("--use-events", default=None, choices=["auto", "true", "false"],
                    help="special-date inputs (default: the model preset decides; v0.4.0 = true)")
    ap.add_argument("--no-breakdowns", action="store_true")
    ap.add_argument("--no-items", action="store_true")
    ap.add_argument("--item-service-level", type=float, default=0.90, choices=[0.80, 0.90, 0.95, 0.98])
    ap.add_argument("--wage", type=float, default=None, help="average hourly wage (labor dollars in local outputs only)")
    ap.add_argument("--burden", type=float, default=None, help="payroll burden multiplier, e.g. 1.10")
    ap.add_argument("--backtest-days", type=int, default=364)
    ap.add_argument("--backtest-step", type=int, default=3)
    ap.add_argument("--max-staleness-days", type=int, default=3,
                    help="refuse to forecast if the data's last sales date is older than this")
    ap.add_argument("--mode", default="auto", choices=["auto", "quick", "full"],
                    help="full = forecast plus a year of honesty testing; quick = retrain reusing the last full run's settings")
    ap.add_argument("--model-tag", default=None, help="label for side-by-side version comparison (default v<version>)")
    ap.add_argument("--model-preset", default=None, choices=sorted(MODEL_PRESETS))
    ap.add_argument("--weather-mode", default="forecast", choices=["forecast", "oracle"],
                    help="oracle = use observed weather for days 1-7 (research only; overstates accuracy)")
    ap.add_argument("--dashboard", action="store_true", help="also write an HTML dashboard (needs plotly)")
    a = ap.parse_args()
    cfg = load_settings(a.settings)
    ch = {k: v for k, v in dict(horizon_days=a.horizon, avg_hourly_wage=a.wage, burden_multiplier=a.burden).items() if v is not None}
    if a.burden is not None:
        ch["burden_note"] = "set on the command line"
    cfg = dataclasses.replace(cfg, **ch)
    ue = {None: None, "auto": "auto", "true": True, "false": False}[a.use_events]
    res = run(a.data, cfg, out_dir=a.out, cache_dir=a.cache, backtest_days=a.backtest_days, backtest_step=a.backtest_step,
              max_staleness_days=None if a.as_of else a.max_staleness_days, as_of=a.as_of, use_events=ue,
              breakdowns=not a.no_breakdowns, items=not a.no_items, item_service_level=a.item_service_level,
              notes_path=a.notes, mode=a.mode, model_tag=a.model_tag, weather_mode=a.weather_mode,
              model_preset=a.model_preset)
    if a.dashboard:
        from .dashboard import write_dashboard
        write_dashboard(res, cfg, a.out)
    m = res["manifest"]
    print(f"done: {m['forecast_first_date']} -> {m['forecast_last_date']} | trained on {m['n_training_days']} days through "
          f"{m['data_last_date']} | {m['event_decision']}")


if __name__ == "__main__":
    main()
