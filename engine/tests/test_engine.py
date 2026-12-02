"""Engine tests. Run: python -m pytest -q tests/   (no network needed)

Unit tests use small hand-made fixtures. The end-to-end test runs the made-up demo restaurant with its saved weather.
"""
import json
import os
import shutil
import tempfile

import numpy as np
import pandas as pd
import pytest
import requests

from restaurant_forecast import config, weather
from restaurant_forecast.config import LocationConfig, load_settings

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEMO = os.path.join(ROOT, "demo")
CFG = LocationConfig(key="t", name="Test", city="Test", latitude=40.0, longitude=-83.0)


# ---- weather: a failed run must keep what was downloaded; a second run downloads only recent days
def _fake_hourly(a, b):
    t = pd.date_range(a, pd.Timestamp(b) + pd.Timedelta(hours=23), freq="h")
    d = {"time": list(t.strftime("%Y-%m-%dT%H:%M"))}
    for v in weather.HOURLY_VARS + ["snow_depth"]:
        d[v] = [0.0] * len(t)
    d["temperature_2m"] = [10.0] * len(t)
    return {"hourly": d}


def test_weather_progress_saved_when_a_later_chunk_fails(monkeypatch, tmp_path):
    calls = {"n": 0}

    def fake(url, cfg, **p):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise requests.HTTPError("429 from archive-api.open-meteo.com")
        return _fake_hourly(p["start_date"], p["end_date"])
    monkeypatch.setattr(weather, "_request", fake)
    monkeypatch.setattr(weather, "PAUSE_S", 0)
    D = weather.get_observed(CFG, "2024-01-01", "2025-12-31", cache_dir=str(tmp_path))
    assert "used saved weather" in (D.attrs.get("weather_warning") or "")
    saved = pd.read_csv(tmp_path / "weather_obs_t.csv", index_col=0, parse_dates=True)
    assert saved.index.max() >= pd.Timestamp("2024-12-30")            # the first yearly chunk was kept


def test_weather_second_run_only_downloads_recent_days(monkeypatch, tmp_path):
    seen = []

    def fake(url, cfg, **p):
        seen.append((p["start_date"], p["end_date"]))
        return _fake_hourly(p["start_date"], p["end_date"])
    monkeypatch.setattr(weather, "_request", fake)
    monkeypatch.setattr(weather, "PAUSE_S", 0)
    weather.get_observed(CFG, "2024-01-01", "2025-12-31", cache_dir=str(tmp_path))
    seen.clear()
    weather.get_observed(CFG, "2024-01-01", "2026-01-06", cache_dir=str(tmp_path))
    assert len(seen) == 1 and pd.Timestamp(seen[0][0]) >= pd.Timestamp("2025-12-21")


# ---- a different `holidays` version (one that added a state holiday) moved the forecast: a library change forces a full run
def test_library_change_forces_full_run(tmp_path):
    from restaurant_forecast import state
    cfg = CFG
    state.save_state(str(tmp_path), cfg, dict(created_for_date="2026-11-25"), {"x": pd.DataFrame({"a": [1]})})
    assert state.load_state(str(tmp_path), cfg, "2026-11-26", log=lambda *a: None) is not None
    import json
    p = tmp_path / f"state_{cfg.key}_meta.json"
    m = json.load(open(p)); m["libraries"]["holidays"] = "0.1"; json.dump(m, open(p, "w"))
    msgs = []
    assert state.load_state(str(tmp_path), cfg, "2026-11-26", log=msgs.append) is None
    assert "library versions changed" in msgs[0]


def test_weather_unavailable_uses_saved_weather(monkeypatch, tmp_path):
    def ok(url, cfg, **p):
        return _fake_hourly(p["start_date"], p["end_date"])
    monkeypatch.setattr(weather, "_request", ok); monkeypatch.setattr(weather, "PAUSE_S", 0)
    weather.get_observed(CFG, "2025-01-01", "2025-12-31", cache_dir=str(tmp_path))

    def down(url, cfg, **p):
        raise weather.WeatherUnavailable("offline")
    monkeypatch.setattr(weather, "_request", down)
    D = weather.get_observed(CFG, "2025-01-01", "2026-01-03", cache_dir=str(tmp_path))
    assert len(D) >= 365 and "used saved weather" in D.attrs["weather_warning"]


# ---- v0.4.0 model settings, kept switchable by preset
def test_v040_preset_settings():
    from restaurant_forecast import model
    p = model.MODEL_PRESETS["v0.4.0"]
    assert model.DEFAULT_PRESET == "v0.4.0" and CFG.model_preset == "v0.4.0"
    assert model.lgb_params("v0.4.0")["num_leaves"] == 7 and p["events"] == "on" and p["range_window"] == 120
    # everything not tuned stays as in v0.3.2
    changed = {k for k in model.LGB_PARAMS if model.lgb_params("v0.4.0")[k] != model.LGB_PARAMS[k]}
    assert changed == {"num_leaves"}


def test_v032_preset_reproduces_old_settings():
    from restaurant_forecast import model
    old = dict(objective="l2", learning_rate=0.05, n_estimators=400, num_leaves=15, min_child_samples=30, subsample=0.8,
               subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0, verbose=-1, n_jobs=1)
    assert model.lgb_params("v0.3.2") == old
    assert model.MODEL_PRESETS["v0.3.2"]["events"] == "auto" and model.MODEL_PRESETS["v0.3.2"]["range_window"] == 90
    with pytest.raises(ValueError):
        model.preset("v9")


def test_use_events_resolution():
    from restaurant_forecast.pipeline import resolve_use_events
    assert resolve_use_events(None, "v0.4.0") is True
    assert resolve_use_events(None, "v0.3.2") == "auto"
    assert resolve_use_events(False, "v0.4.0") is False          # an explicit option always wins
    assert resolve_use_events("auto", "v0.4.0") == "auto"


def test_fit_uses_given_settings():
    from restaurant_forecast import model
    rng = np.random.default_rng(0)
    R = pd.DataFrame({"a": rng.normal(size=400), "b": rng.normal(size=400)})
    R["lvl28"] = 100.0; R["sdw4"] = 100.0; R["y"] = 100 * np.exp(0.1 * R.a + 0.05 * rng.normal(size=400))
    m = model.fit(R, ["a", "b"], model.lgb_params("v0.4.0"))
    assert m.get_params()["num_leaves"] == 7
    assert m.booster_.dump_model()["tree_info"][0]["num_leaves"] <= 7


def test_range_window_setting_is_used():
    from restaurant_forecast import model
    end = pd.Timestamp("2026-06-30")
    dates = pd.date_range(end - pd.Timedelta(days=119), end)
    # days 91-120 back are 30% misses, the last 90 days are 1% misses: the 120-day window must see the big ones
    y = np.where(dates <= end - pd.Timedelta(days=90), 130.0, 101.0)
    B = pd.DataFrame({"date": dates, "h": 3, "y": y, "model": 100.0})
    q90 = model.interval_table_recent(B, "model", end, window_days=90)
    q120 = model.interval_table_recent(B, "model", end, window_days=120)
    assert q120.loc["1-7", 0.9] > q90.loc["1-7", 0.9] + 0.1


def test_model_preset_changes_settings_hash(tmp_path):
    # a quick run must never reuse a full run made with other model settings
    import dataclasses
    from restaurant_forecast import state
    a = CFG; b = dataclasses.replace(a, model_preset="v0.3.2")
    assert state.config_hash(a) != state.config_hash(b)
    state.save_state(str(tmp_path), b, dict(created_for_date="2026-11-25"), {"x": pd.DataFrame({"a": [1]})})
    msgs = []
    assert state.load_state(str(tmp_path), a, "2026-11-26", log=msgs.append) is None and "settings changed" in msgs[0]


def test_state_with_missing_tables_forces_full_run(tmp_path):
    # if saved-state tables vanish, the next run must notice and do a full run instead of crashing
    from restaurant_forecast import state
    cfg = CFG
    state.save_state(str(tmp_path), cfg, dict(created_for_date="2026-11-25"), {"bt_net_sales": pd.DataFrame({"a": [1]})})
    assert state.load_state(str(tmp_path), cfg, "2026-11-26", log=lambda *a: None) is not None
    os.remove(tmp_path / f"state_{cfg.key}_bt_net_sales.csv.gz")
    msgs = []
    assert state.load_state(str(tmp_path), cfg, "2026-11-26", log=msgs.append) is None and "missing" in msgs[0]


def test_placeholder_jobs_stay_out_of_labor():
    import dataclasses
    from restaurant_forecast.data import build_labor
    cfg = dataclasses.replace(CFG, labor_exclude_jobs=("Training shift", "Open drawer"))
    d = pd.Timestamp("2026-11-02")
    ld = pd.DataFrame({"business_date": [d] * 3, "job": ["Cook", "Training shift", "Open drawer"], "total_hours": [8.0, 5.0, 21.0]})
    lh = pd.DataFrame({"business_date": [d] * 3, "local_hour": 9, "job": ["Cook", "Training shift", "Open drawer"],
                       "staff_hours_on_clock": [1.0, 1.0, 1.0]})
    LJ, LH = build_labor({"labor_daily": ld, "labor_hourly": lh}, cfg)
    assert list(LJ.columns) == ["Cook"] and set(LH.job) == {"Cook"}


def test_no_labor_data_means_no_labor_tables():
    from restaurant_forecast.data import build_labor
    assert build_labor({"daily": pd.DataFrame()}, CFG) == (None, None)


# ---- public package: settings file, simple CSV, special dates
def test_demo_settings_load():
    cfg = load_settings(os.path.join(DEMO, "settings.json"))
    assert cfg.key == "demo" and cfg.holiday_subdiv == "OH" and isinstance(cfg.closed_holidays, tuple)
    assert os.path.isabs(cfg.special_dates_csv) and os.path.exists(cfg.special_dates_csv)


def test_unknown_setting_is_refused(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(dict(key="x", name="x", city="x", latitude=1, longitude=1, wage=15)))
    with pytest.raises(ValueError, match="unknown settings"):
        load_settings(str(p))


def test_simple_csv_alone_is_enough(tmp_path):
    from restaurant_forecast.data import load_export
    from restaurant_forecast.quality import check
    days = pd.date_range("2025-01-01", periods=60)
    pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "net_sales": 1000.0, "checks": 70}).to_csv(tmp_path / "sales.csv", index=False)
    raw = load_export(str(tmp_path / "sales.csv"))
    assert set(raw) == {"daily"} and raw["daily"].business_date.dtype.kind == "M"
    assert not [r for r in check(raw, CFG) if r["level"] == "FAIL"]


def test_simple_folder_with_hourly_and_labor(tmp_path):
    from restaurant_forecast.data import load_export
    d = "2025-01-01"
    pd.DataFrame({"date": [d], "net_sales": [100.0], "checks": [10]}).to_csv(tmp_path / "daily.csv", index=False)
    pd.DataFrame({"date": [d, d], "hour": [11, 12], "net_sales": [40.0, 60.0], "checks": [4, 6]}).to_csv(tmp_path / "hourly.csv", index=False)
    pd.DataFrame({"date": [d, d], "hour": [11, 12], "job": ["Cook", "Cook"], "hours": [1.0, 1.0]}).to_csv(tmp_path / "labor.csv", index=False)
    raw = load_export(str(tmp_path))
    assert set(raw) == {"daily", "hourly", "labor_daily", "labor_hourly"}
    assert float(raw["labor_daily"].total_hours.sum()) == 2.0 and "hour_opened" in raw["hourly"]


def test_special_dates_become_inputs(tmp_path):
    from restaurant_forecast.events import special_date_features
    p = tmp_path / "sd.csv"
    pd.DataFrame({"date": ["2025-03-03", "2025-03-08", "2025-03-05"], "end_date": ["2025-03-04", "", ""],
                  "label": ["No School", "no school", "Street Fair"]}).to_csv(p, index=False)
    X = special_date_features(str(p), pd.date_range("2025-03-01", "2025-03-10"))
    assert set(X.columns) == {"no_school", "street_fair", "school_day_off_weekday"}
    assert X.no_school.sum() == 3 and X.school_day_off_weekday.sum() == 2      # Sat Mar 8 is not a weekday


# ---- end to end on the made-up demo restaurant, offline, with its saved weather
def test_demo_end_to_end_full_then_quick(monkeypatch):
    from restaurant_forecast import pipeline

    def offline(*a, **k):
        raise weather.WeatherUnavailable("tests run offline")
    monkeypatch.setattr(weather, "_request", offline)
    cfg = load_settings(os.path.join(DEMO, "settings.json"))
    cache = tempfile.mkdtemp(); out = tempfile.mkdtemp()
    for f in os.listdir(os.path.join(DEMO, "weather")):
        shutil.copy(os.path.join(DEMO, "weather", f), cache)
    last = pd.read_csv(os.path.join(DEMO, "data", "daily_sales.csv")).date.max()
    kw = dict(out_dir=out, cache_dir=cache, today=last, log=lambda *a: None, backtest_days=91, backtest_step=7, n_jobs=1)
    full = pipeline.run(os.path.join(DEMO, "data"), cfg, mode="full", **kw)
    quick = pipeline.run(os.path.join(DEMO, "data"), cfg, mode="auto", **kw)
    assert quick["manifest"]["run_scope"] == "quick"
    fc = full["forecast"]
    assert len(fc) == cfg.horizon_days and (fc.net_sales[~fc.closed] > 0).all() and "labor_hours" in fc
    d = (fc[["net_sales", "checks"]] - quick["forecast"][["net_sales", "checks"]]).abs().max().max()
    assert d < 1e-6
    acc = full["accuracy"]
    assert set(acc.method) >= {"model", "naive_4wk"}


def test_non_requests_network_error_falls_back_to_saved_weather(tmp_path, monkeypatch):
    """In the browser a failed download raises a JavaScript error; it must count as 'weather unreachable'."""
    import pandas as pd
    from restaurant_forecast import weather as W
    from restaurant_forecast.config import LocationConfig

    class JsException(Exception):
        pass

    def boom(*a, **k):
        raise JsException("NetworkError: Failed to load")
    monkeypatch.setattr(W.requests, "get", boom)
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    cfg = LocationConfig(key="t", name="t", city="c", latitude=1.0, longitude=1.0, timezone="UTC")
    saved = pd.DataFrame({"temperature_2m_max": [1.0, 2.0]}, index=pd.DatetimeIndex(["2026-01-01", "2026-01-02"], name="date"))
    saved.to_csv(tmp_path / "weather_obs_t.csv")
    D, warn = W._incremental(str(tmp_path / "weather_obs_t.csv"), "2026-01-01", "2026-01-04",
                             lambda a, b: W._request(W.ARCHIVE, cfg, hourly="x", start_date=str(a.date()), end_date=str(b.date())))
    assert len(D) == 2 and warn and "unreachable" in warn
