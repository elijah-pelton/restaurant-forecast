"""End-to-end run: load -> data-quality gate -> retrain from scratch -> forecast -> breakdowns, items, labor -> outputs.

Every run RETRAINS FROM SCRATCH on all settled data. Two scopes:
  full  (weekly, or whenever saved settings are missing/stale): + a year of backtests -> accuracy, calibrated ranges, which
        inputs/methods to use, item safety stock, same-day settings; saves them as the model state.
  quick (nightly): reuses that state's decisions and error statistics; skips the backtests (~5-10x faster).
"""
import hashlib
import json
import os
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import __version__
from .state import library_versions
from .calendar_features import calendar_features, known_closures
from .data import CHANNELS, DAYPARTS, build_daily, build_labor, build_series, load_toast_export
from .events import event_features, last_special_date
from .intraday import fit_intraday
from .items import backtest_items, forecast_items, item_daily, item_plan_from_stats, item_stats
from .labor import fit_labor, hourly_plan, hourly_profiles, labor_dollars, predict_labor
from . import model as model_mod
from .model import BASE_FEATS, apply_intervals, backtest, build_rows, fit, interval_table_recent, lgb_params, predict, preset, wape
from .notes import apply_overrides, load_notes, training_exclusions
from .quality import gate
from .specials import SpecialDays, blend
from .state import load_state, save_state
from .tracker import archive, compare_versions, scorecard
from .weather import WCOLS, build_bundle

TARGETS = ["net_sales", "checks"]
BT_COLS = ["origin", "date", "h", "y", "model", "model_no_events", "trimmed_6wk", "sdw4", "sdw1"]


class StaleDataError(RuntimeError):
    pass


def resolve_use_events(use_events, preset_name):
    """None -> the preset decides ("on" -> True, "auto" -> "auto"). An explicit True / False / "auto" always wins."""
    if use_events is None:
        return True if preset(preset_name)["events"] == "on" else "auto"
    return use_events


def _fingerprint(path):
    h = hashlib.sha256()
    if os.path.isdir(path):
        for root, _, files in sorted(os.walk(path)):
            for f in sorted(files):
                with open(os.path.join(root, f), "rb") as fh:
                    h.update(fh.read())
    else:
        with open(path, "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:16]


def _rows(y, ctx):
    R = build_rows(y, ctx["origins"], ctx["H"], ctx["C"], ctx["WB"], ctx["wx_days"], ctx["E"])
    return R[~R.date.isin(ctx["excluded"])]


def _final(R, feats, last, params=None):
    m = fit(R[R.date <= last], feats, params)
    F = R[R.origin == last].set_index("date").copy()
    F["pred"] = predict(m, F, feats)
    return F, pd.Series(m.booster_.feature_importance("gain"), index=feats)


def _bt_from_csv(df):
    df = df.copy()
    for c in ("origin", "date"):
        df[c] = pd.to_datetime(df[c])
    return df.reset_index(drop=True)


def run(export_path, cfg, out_dir="out", cache_dir="cache", backtest_days=364, backtest_step=3,
        max_staleness_days=None, today=None, as_of=None, use_events=None, breakdowns=True, items=True,
        intraday=True, item_service_level=0.90, notes_path=None, weather_mode="forecast", mode="auto",
        model_tag=None, n_jobs=None, model_preset=None, log=print, progress=None):
    """Options:
      mode        "auto" (quick if a valid weekly state exists, else full) | "quick" | "full"
      as_of       re-run as if it were that date (data after it ignored; archived weather forecasts only; always full)
      use_events  True | False | "auto" (keep event inputs only if they beat the no-event model in the backtest) |
                  None (default: the model preset decides; v0.4.0 = on, v0.3.2 = auto)
      model_tag   label stored with archived forecasts, for side-by-side (champion/challenger) comparison
      model_preset model settings by version (model.MODEL_PRESETS); default = the location's cfg.model_preset
      progress    optional callback progress(stage, **info) for a progress screen. Stages, in order: load, check, weather,
                  test (done=, total= forecast starts; full runs only, counted when n_jobs == 1), forecast, breakdowns, labor, done
    """
    say = progress or (lambda stage, **info: None)
    t0 = time.time()
    run_at = datetime.now(timezone.utc)
    n_jobs = n_jobs or max(1, min(8, os.cpu_count() or 1))
    model_tag = model_tag or f"v{__version__}"
    if model_preset:
        import dataclasses
        cfg = dataclasses.replace(cfg, model_preset=model_preset)
    MP = preset(cfg.model_preset); params = lgb_params(cfg.model_preset)
    use_events = resolve_use_events(use_events, cfg.model_preset)
    log(f"model settings: {cfg.model_preset} (leaves {params['num_leaves']}, school inputs {use_events}, ranges {MP['range_window']} days)")
    os.makedirs(out_dir, exist_ok=True)
    H = cfg.horizon_days; sw = cfg.schedule_window
    say("load")
    raw = load_toast_export(export_path, as_of=as_of)
    last = raw["daily"].business_date.max()
    today = pd.Timestamp(as_of or today or pd.Timestamp.now(tz=cfg.timezone).date())
    dq = gate(raw, cfg, today)                                   # raises DataQualityError on FAIL
    for r in dq:
        log(f"data check {r['level']}: {r['check']} — {r['detail']}")
    stale = (today - last).days
    if max_staleness_days is not None and stale > max_staleness_days:
        raise StaleDataError(f"data ends {last.date()}, {stale} days before {today.date()} — refresh the data first")

    notes = load_notes(notes_path or getattr(cfg, "notes_csv", None))
    note_excl = training_exclusions(notes, last)
    S = build_daily(raw, cfg, last + pd.Timedelta(days=H))
    for d in note_excl:
        if d in S.index and S.at[d, "status"] == "open":
            S.loc[d, ["net_sales", "checks"]] = np.nan
            S.at[d, "status"] = "partial"
    cal = S.index
    excluded = list(S.index[S.status.isin(["closed", "partial"])])
    unsettled = list(pd.date_range(last - pd.Timedelta(days=cfg.settle_days - 1), last)) if cfg.settle_days > 0 else []
    Y = build_series(raw, S)
    log(f"data {cal[0].date()}..{last.date()} | open days {int((S.status == 'open').sum())} | excluded {len(excluded)}")

    say("check", report=dq, first=str(cal[0].date()), last=str(last.date()), open_days=int((S.status == "open").sum()),
      has_hourly="hourly" in raw, has_labor="labor_daily" in raw)
    say("weather")
    WB = build_bundle(cfg, cal, last, live=as_of is None, oracle=(weather_mode == "oracle"), cache_dir=cache_dir, log=log)
    C = calendar_features(cal, cfg)
    E = event_features(cfg, cal) if use_events else pd.DataFrame(index=cal)
    if use_events and getattr(cfg, "event_feature_allowlist", None):
        E = E[[c for c in cfg.event_feature_allowlist if c in E.columns]]
    cal_warning = None
    sc_end = last_special_date(cfg.special_dates_csv) if len(E.columns) else None
    if sc_end is not None and sc_end < last + pd.Timedelta(days=H):
        cal_warning = f"special-dates file ends {sc_end.date()}; later days are treated as ordinary days — add the coming dates"
        log("WARNING: " + cal_warning)
    last_origin = last - pd.Timedelta(days=H)
    ctx = dict(origins=[d for d in cal if cal[0] + pd.Timedelta(days=35) <= d <= last], H=H, C=C, WB=WB,
               wx_days=cfg.weather_forecast_days, E=E, excluded=excluded + unsettled, last=last,
               bt_origins=list(pd.date_range(end=last_origin, start=last_origin - pd.Timedelta(days=backtest_days),
                                             freq=f"{backtest_step}D")))
    base = BASE_FEATS + WCOLS
    ev_feats = base + list(E.columns)
    sdays = SpecialDays(cfg, range(cal[0].year - 1, cal[-1].year + 2))
    known_zero = known_closures(cal[cal > last], cfg)

    state = None
    if mode in ("auto", "quick") and as_of is None:
        state = load_state(cache_dir, cfg, last, log=log)
    full = state is None
    if mode == "quick" and full:
        log("quick run requested but no valid saved state — running full")
    scope = "full" if full else "quick"
    log(f"run scope: {scope}")

    # ---------------- primary targets
    Rs, F_, BT, imps, iv = {}, {}, {}, {}, {}
    for t in TARGETS:
        Rs[t] = _rows(Y[t], ctx)
    if full:
        n_bd = sum(1 for c in Y if c.startswith(("channel:", "daypart:"))) if breakdowns else 0
        tick = {"done": 0, "total": len(ctx["bt_origins"]) * (len(TARGETS) + n_bd)}

        def _tick():
            tick["done"] += 1
            say("test", done=tick["done"], total=tick["total"])
        model_mod.FOLD_DONE = _tick
        say("test", done=0, total=tick["total"])
        sets = {"model": ev_feats}
        if len(E.columns):
            sets["model_no_events"] = base
        for t in TARGETS:
            B = backtest(Rs[t][Rs[t].date <= last], ctx["bt_origins"], sets, n_jobs=n_jobs, params=params)
            for c in ("model", "model_no_events"):
                if c in B:
                    B[c], _ = blend(B, Y[t], sdays, pred_col=c)        # special-day handling, past occurrences only
            BT[t] = B
        if "model_no_events" in sets:
            g = {t: BT[t][BT[t].h.between(*sw)] for t in TARGETS}
            w_ev = np.mean([wape(g[t].y, g[t].model) for t in TARGETS]); w_no = np.mean([wape(g[t].y, g[t].model_no_events) for t in TARGETS])
            keep = use_events is True or (use_events == "auto" and w_ev < w_no - 0.1)
            event_decision = f"event inputs {'KEPT' if keep else 'DROPPED'}: schedule-window miss {w_ev:.2f}% with vs {w_no:.2f}% without"
            if not keep:
                for t in TARGETS:
                    BT[t] = BT[t].assign(model=BT[t].model_no_events)
        else:
            keep, event_decision = False, "no event inputs"
        feats = ev_feats if keep else base
        for t in TARGETS:
            iv[t] = interval_table_recent(BT[t], "model", last, window_days=MP["range_window"])
    else:
        meta = state["meta"]; T = state["tables"]
        feats = meta["features"]; event_decision = meta["event_decision"] + f" (from full run for {meta['created_for_date']})"
        for t in TARGETS:
            BT[t] = _bt_from_csv(T[f"bt_{t}"])
            q = T["intervals"]; q = q[q.target == t].set_index("bucket")[["q10", "q90", "sd"]]
            q.columns = [0.1, 0.9, "sd"]; iv[t] = q
    log(event_decision)
    ctx_e = ctx if len(feats) > len(base) else dict(ctx, E=pd.DataFrame(index=cal))

    say("forecast")
    fidx = pd.date_range(last + pd.Timedelta(days=1), periods=H)
    fc = pd.DataFrame(index=fidx); fc["h"] = range(1, H + 1)
    special_applied = {}
    for t in TARGETS:
        F, imps[t] = _final(Rs[t], feats, last, params)
        F["origin"] = last
        F["pred"], app = blend(F.reset_index().rename(columns={"index": "date"}).assign(model=F.pred.values), Y[t], sdays)
        special_applied[t] = app
        lo, hi, sd = apply_intervals(F.pred.values, F.h.values, iv[t])
        F["lo80"], F["hi80"], F["sd"] = lo, hi, sd
        F.loc[F.index.isin(list(known_zero)), ["pred", "lo80", "hi80", "sd"]] = 0
        F_[t] = F
        r = F.reindex(fidx)
        fc[t] = r.pred; fc[f"{t}_low80"] = r.lo80; fc[f"{t}_high80"] = r.hi80
    fc["closed"] = fc.index.isin(list(known_zero))
    fc["holiday_adjusted"] = pd.Series(special_applied["net_sales"], index=F_["net_sales"].index).reindex(fidx).fillna(False).astype(bool).values
    overrides = apply_overrides(fc, notes, last)
    fc["avg_check"] = fc.net_sales / fc.checks.replace(0, np.nan)
    Wd = WB.display(fidx)
    Wd.loc[fc.h.values > cfg.weather_forecast_days, "basis"] = "seasonal normals"
    Nf = WB.N.reindex(fidx); use_n = (Wd.basis == "seasonal normals").values
    for src, out, f in [("temperature_2m_max", "temp_high_F", lambda c: c * 9 / 5 + 32), ("temperature_2m_min", "temp_low_F", lambda c: c * 9 / 5 + 32),
                        ("precipitation_sum", "precip_in", lambda c: c / 25.4), ("snowfall_sum", "snow_in", lambda c: c / 2.54)]:
        fc[out] = np.where(use_n, f(Nf[src]), f(Wd[src].astype(float)))
    fc["weather_basis"] = Wd.basis.values
    for c in E.columns:
        fc[f"event_{c}"] = E.reindex(fidx)[c].values

    # ---------------- breakdowns (channels, dayparts), reconciled to the daily totals
    bd_acc, method_used = [], {}
    if breakdowns:
        say("breakdowns")
        if not full:
            Tm = state["tables"]
            method_used = Tm["methods"].method_used.to_dict() if "methods" in Tm else {}
            bd_acc = Tm["breakdown_acc"].reset_index(drop=True) if "breakdown_acc" in Tm else []
        groups = {"channel": [f"channel:{c}" for c in CHANNELS], "daypart": [f"daypart:{d}" for d in DAYPARTS]}
        for gname, members in groups.items():
            for t in TARGETS:
                cols = [f"{m}:{t}" for m in members if f"{m}:{t}" in Y]
                parts, pB = {}, {}
                for c in cols:
                    Rc = _rows(Y[c], ctx_e)
                    if full:
                        B = backtest(Rc[Rc.date <= last], ctx["bt_origins"], {"model": feats}, n_jobs=n_jobs, params=params)
                        gs = B[B.h.between(*sw) & (B.y > 0)]
                        method_used[c] = "same-weekday average" if wape(gs.y, gs.sdw4) < wape(gs.y, gs.model) else "model"
                        pB[c] = (B.assign(model=B.sdw4) if method_used[c] != "model" else B).set_index(["origin", "date"])
                    if method_used.get(c, "model") == "model":
                        Fc, _ = _final(Rc, feats, last, params); parts[c] = Fc.pred.reindex(fidx)
                    else:
                        parts[c] = Rc[Rc.origin == last].set_index("date").sdw4.reindex(fidx)
                P = pd.DataFrame(parts).clip(lower=0).fillna(0)
                P = P.mul(fc[t] / P.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
                for c in cols:
                    fc[c.replace(":", "_")] = P[c]
                if full:
                    tot = BT[t].set_index(["origin", "date"]).model
                    raw_sum = sum(pB[c].model for c in cols)
                    for c in cols:
                        j = pB[c].assign(rec=pB[c].model * (tot / raw_sum)).dropna(subset=["rec"]); j = j[j.y > 0]
                        for wn, (a, b) in {"days 1-7": (1, 7), f"days {sw[0]}-{sw[1]} (schedule)": sw}.items():
                            gg = j[j.h.between(a, b)]
                            bd_acc.append(dict(group=gname, series=c, method_used=method_used[c], window=wn,
                                               wape_pct=wape(gg.y, gg.rec), naive_wape_pct=wape(gg.y, gg.sdw4)))
        bd_acc = pd.DataFrame(bd_acc)
    bd_acc = pd.DataFrame(bd_acc)

    # ---------------- labor
    say("labor")
    LJ, LH = build_labor(raw, cfg)
    HP = pd.DataFrame(); LB = None
    if LJ is not None:
        LJ = LJ.reindex(cal[cal <= last]).fillna(0)
        LF = predict_labor(fit_labor(LJ, S, last), fidx, fc.checks.fillna(0).values)
        for j in LF.columns:
            fc[f"hours_{j.lower()}"] = LF[j]
        fc["labor_hours"] = LF.sum(axis=1)
        for c, v in labor_dollars(fc.labor_hours, cfg).items():
            fc[c] = v
        if "wage_dollars" in fc:
            fc["wage_pct_of_sales"] = 100 * fc.wage_dollars / fc.net_sales.replace(0, np.nan)
        if LH is not None and "hourly" in raw:
            js, cs, ss = hourly_profiles(LH, raw["hourly"], last, excluded)
            HP = hourly_plan(LF, fc.fillna(0), js, cs, ss)
    if full and LJ is not None:
        rows = []
        for o, g in BT["checks"].groupby("origin"):
            p = predict_labor(fit_labor(LJ, S, o), g.date, g.model.values).sum(axis=1).values
            rows.append(pd.DataFrame({"h": g.h.values, "pred": p, "act": LJ.reindex(g.date)[LF.columns].sum(axis=1).values}))
        LB = pd.concat(rows)

    # ---------------- items
    item_daily_plan = item_order = None; istats = None
    if items and "items" in raw:
        Q, cats = item_daily(raw, S)
        P = forecast_items(Q, S.checks, fc.checks.fillna(0), last)
        if full or "item_stats" not in state["tables"]:
            istats = item_stats(backtest_items(Q, S.checks, BT["checks"]), cfg.order_horizon)
        else:
            istats = state["tables"]["item_stats"]
        item_daily_plan, item_order = item_plan_from_stats(P, istats, cats, cfg.order_horizon, service=item_service_level)
        log(f"items: {Q.shape[1]} items | order window {item_order.attrs['window_start']}..{item_order.attrs['window_end']}")

    # ---------------- same-day settings
    intraday = intraday and "hourly" in raw
    if intraday and full:
        intraday_params, intraday_eval = fit_intraday(raw["hourly"], BT, S)
    elif intraday:
        ti = state["tables"].get("intraday", pd.DataFrame(columns=["metric", "cutoff", "beta"]))
        intraday_params = {(r.metric, int(r.cutoff)): float(r.beta) for _, r in ti.iterrows()}
        intraday_eval = state["tables"].get("intraday_eval", pd.DataFrame())
    else:
        intraday_params, intraday_eval = {}, pd.DataFrame()

    # ---------------- accuracy (full: computed; quick: from the weekly state)
    windows = {f"all days 1-{H}": (1, H), f"day {cfg.order_horizon} (ordering)": (cfg.order_horizon, cfg.order_horizon),
               f"days {sw[0]}-{sw[1]} (schedule)": sw, "days 1-7": (1, 7)}
    if full:
        acc = []
        for t, B in BT.items():
            B = B[B.trimmed_6wk.notna()].assign(naive_4wk=B.sdw4, naive_lastweek=B.sdw1)
            BT[t] = B
            for wn, (a, b) in windows.items():
                g = B[B.h.between(a, b)]
                for c in [c for c in ("model", "model_no_events", "trimmed_6wk", "naive_4wk", "naive_lastweek") if c in B]:
                    acc.append(dict(target=t, window=wn, method=c, wape_pct=wape(g.y, g[c]), bias_pct=100 * (g[c] - g.y).sum() / g.y.sum(), n_days=len(g)))
            lo, hi, _ = apply_intervals(B.model.values, B.h.values, interval_table_recent(B, "model", last, window_days=MP["range_window"]))
            acc.append(dict(target=t, window="80% range coverage (last 90 days)", method="model",
                            wape_pct=100 * ((B.y >= lo) & (B.y <= hi))[B.date > last - pd.Timedelta(days=90)].mean(), bias_pct=np.nan, n_days=len(B)))
        for wn, (a, b) in (windows.items() if LB is not None else []):
            g = LB[LB.h.between(a, b)]
            acc.append(dict(target="labor_hours", window=wn, method="model", wape_pct=wape(g.act, g.pred),
                            bias_pct=100 * (g.pred - g.act).sum() / g.act.sum(), n_days=len(g)))
        acc = pd.DataFrame(acc)
        by_h = pd.concat({t: B.groupby("h")[["y", "model", "trimmed_6wk", "naive_4wk"]].apply(lambda x: pd.Series({c: wape(x.y, x[c]) for c in ("model", "trimmed_6wk", "naive_4wk")}))
                          for t, B in BT.items()})
        drift = {}
        for t, B in BT.items():
            rec = B[B.origin >= B.origin.max() - pd.Timedelta(weeks=8)]
            drift[t] = dict(recent_wape=round(float(wape(rec.y, rec.model)), 2), overall_wape=round(float(wape(B.y, B.model)), 2))
            drift[t]["flag"] = bool(drift[t]["recent_wape"] > 1.3 * drift[t]["overall_wape"])
        state_meta = save_state(cache_dir, cfg, dict(created_for_date=str(last.date()), created_at=run_at.isoformat(timespec="seconds"),
                                                     features=feats, event_decision=event_decision, drift=drift,
                                                     backtest=dict(origins=len(ctx["bt_origins"]), first=str(ctx["bt_origins"][0].date()),
                                                                   last=str(ctx["bt_origins"][-1].date()), step_days=backtest_step)),
            {**{f"bt_{t}": BT[t][[c for c in BT_COLS if c in BT[t]]] for t in TARGETS},
             "intervals": pd.concat([iv[t].rename(columns={0.1: "q10", 0.9: "q90"}).assign(target=t).rename_axis("bucket").reset_index() for t in TARGETS]),
             "accuracy": acc, "by_h": by_h.reset_index().rename(columns={"level_0": "target"}),
             "breakdown_acc": bd_acc, "methods": pd.Series(method_used, name="method_used").to_frame(),
             **({"item_stats": istats} if istats is not None else {}),
             "intraday": pd.DataFrame([dict(metric=m, cutoff=c, beta=b) for (m, c), b in intraday_params.items()]),
             "intraday_eval": intraday_eval if len(intraday_eval) else pd.DataFrame()})
    else:
        T = state["tables"]; state_meta = state["meta"]
        acc = T["accuracy"].reset_index(drop=True)
        bh = T["by_h"]; by_h = bh.set_index(["target", "h"])[["model", "trimmed_6wk", "naive_4wk"]]
        drift = state_meta["drift"]
        for t in TARGETS:
            BT[t] = BT[t].assign(naive_4wk=BT[t].sdw4, naive_lastweek=BT[t].sdw1)

    # ---------------- archive + tracker + version comparison
    stem = os.path.join(out_dir, cfg.key)
    run_id = run_at.strftime("%Y%m%dT%H%M%SZ")
    hist_path = f"{stem}_forecast_history.csv"
    archive(fc, run_id, last, hist_path, model_tag=model_tag)
    track, track_summary = scorecard(hist_path, S, BT)
    versions = compare_versions(hist_path, S)

    manifest = dict(
        package_version=__version__, libraries=library_versions(), model_tag=model_tag, model_preset=cfg.model_preset,
        model_settings=dict(num_leaves=params["num_leaves"], learning_rate=params["learning_rate"], n_estimators=params["n_estimators"],
                            school_inputs=str(use_events), range_window_days=MP["range_window"]), run_id=run_id, run_at_utc=run_at.isoformat(timespec="seconds"),
        run_scope=scope, duration_seconds=None, n_jobs=n_jobs,
        state_from=state_meta.get("created_for_date"), location=cfg.key, location_name=cfg.name,
        export_fingerprint=_fingerprint(export_path), as_of=str(as_of) if as_of else None,
        data_first_date=str(cal[0].date()), data_last_date=str(last.date()), days_since_last_data=int(stale),
        trained_from_scratch=True, n_training_days=int((S.status == "open").sum()),
        excluded_days={str(d.date()): (f"note: {notes[notes.day == d].type.iloc[0]}" if d in note_excl else cfg.partial_days.get(str(d.date()), S.at[d, "status"])) for d in excluded},
        data_checks=dq, forecast_first_date=str(fidx[0].date()), forecast_last_date=str(fidx[-1].date()), horizon_days=H,
        weather_forecast_days=cfg.weather_forecast_days, order_horizon=cfg.order_horizon, schedule_window=list(sw),
        backtest=state_meta.get("backtest"), accuracy_drift=drift, weather_mode=weather_mode, weather_warning=WB.warning,
        calendar_warning=cal_warning, event_decision=event_decision, event_features_used=[c for c in feats if c in E.columns],
        special_days_adjusted=[str(d.date()) for d, a in zip(F_["net_sales"].index, special_applied["net_sales"]) if a and d in fidx],
        overrides_applied=overrides, intraday_beta={f"{m}@{c}:00": b for (m, c), b in intraday_params.items()},
        labor=dict(avg_hourly_wage=cfg.avg_hourly_wage, wage_note=cfg.wage_note, burden_multiplier=cfg.burden_multiplier,
                   burden_note=cfg.burden_note, excluded_jobs=list(cfg.labor_exclude_jobs)),
        items=None if item_order is None else dict(n_items=int(item_order.shape[0]), service_level=item_service_level,
                                                   order_window=[item_order.attrs["window_start"], item_order.attrs["window_end"]]),
        model_versions=versions.round(2).to_dict("records") if len(versions) else [],
    )
    fc_out = fc.copy(); fc_out.index.name = "date"
    fc_out.round(2).to_csv(f"{stem}_forecast_daily.csv")
    if len(HP):
        HP.round(2).reset_index().to_csv(f"{stem}_forecast_hourly.csv", index=False)
    acc.round(2).to_csv(f"{stem}_accuracy.csv", index=False)
    if len(bd_acc):
        bd_acc.round(2).to_csv(f"{stem}_breakdown_accuracy.csv", index=False)
    if item_order is not None:
        item_order.round(1).to_csv(f"{stem}_item_order_sheet.csv")
        item_daily_plan.round(1).to_csv(f"{stem}_item_daily_prep.csv", index=False)
    if len(track):
        track.round(2).to_csv(f"{stem}_tracker.csv", index=False)
    if len(intraday_eval):
        intraday_eval.round(2).to_csv(f"{stem}_intraday_accuracy.csv", index=False)
    pd.DataFrame(dq if dq else [dict(level="OK", check="all checks passed", detail="")]).to_csv(f"{stem}_data_checks.csv", index=False)

    def recs(df):
        d = df.reset_index() if not isinstance(df.index, pd.RangeIndex) else df.copy()
        for c in d.columns:
            if pd.api.types.is_datetime64_any_dtype(d[c]):
                d[c] = d[c].dt.strftime("%Y-%m-%d")
        return json.loads(d.round(2).to_json(orient="records"))
    manifest["duration_seconds"] = round(time.time() - t0, 1)
    payload = dict(manifest=manifest, daily=recs(fc_out), hourly=recs(HP) if len(HP) else [], accuracy=recs(acc))
    if item_order is not None:
        payload["item_order_sheet"] = recs(item_order)
    with open(f"{stem}_forecast.json", "w") as fh:
        json.dump(payload, fh, indent=1, default=str)
    with open(f"{stem}_run_manifest.json", "w") as fh:
        json.dump(manifest, fh, indent=1, default=str)
    log(f"done in {manifest['duration_seconds']}s ({scope})")
    model_mod.FOLD_DONE = None
    say("done")
    return dict(forecast=fc, hourly=HP, accuracy=acc, accuracy_by_h=by_h, backtest=BT, labor_backtest=LB,
                manifest=manifest, importance=imps, daily=S, series=Y, weather=WB, events=E, calendar=C,
                breakdown_accuracy=bd_acc, item_order=item_order, item_daily=item_daily_plan, tracker=track,
                tracker_summary=track_summary, intraday_params=intraday_params, intraday_eval=intraday_eval,
                versions=versions, raw=raw)
