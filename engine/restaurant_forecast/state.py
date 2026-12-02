"""Weekly 'full' run -> saved model state; nightly 'quick' runs reuse it.

The full run does the slow part (a year of backtests: accuracy tables, calibrated ranges, which inputs/methods to use,
item safety stock, same-day settings). Quick runs still RETRAIN FROM SCRATCH on all data every night; they only reuse
those decisions and error statistics. A state is used only if it matches the package version and the location's
settings, and is at most `max_age_days` old; otherwise the run falls back to a full run.
"""
import dataclasses
import hashlib
import json
import os

import pandas as pd

from . import __version__


def library_versions():
    """Libraries whose version can change the forecast (holidays: which days count as holidays; lightgbm: the model)."""
    import importlib.metadata as md
    out = {}
    for p in ("pandas", "numpy", "lightgbm", "scikit-learn", "holidays"):
        try:
            out[p] = md.version(p)
        except md.PackageNotFoundError:
            out[p] = None
    return out


def config_hash(cfg):
    d = dataclasses.asdict(cfg)
    for k in ("avg_hourly_wage", "burden_multiplier", "burden_note", "wage_note", "notes_csv"):   # cost settings don't change the model
        d.pop(k, None)
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _p(cache_dir, cfg, name):
    return os.path.join(cache_dir, f"state_{cfg.key}_{name}")


def save_state(cache_dir, cfg, meta, tables):
    os.makedirs(cache_dir, exist_ok=True)
    meta = dict(meta, package_version=__version__, config_hash=config_hash(cfg), libraries=library_versions())
    with open(_p(cache_dir, cfg, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=1, default=str)
    for f in os.listdir(cache_dir):                      # drop tables from an older state
        if f.startswith(f"state_{cfg.key}_") and f.endswith(".csv.gz"):
            os.remove(os.path.join(cache_dir, f))
    meta["tables"] = sorted(n for n, df in tables.items() if df is not None and len(df))
    with open(_p(cache_dir, cfg, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=1, default=str)
    for name, df in tables.items():
        if df is None or len(df) == 0:
            continue
        df.to_csv(_p(cache_dir, cfg, f"{name}.csv.gz"), index=True)
    return meta


def load_state(cache_dir, cfg, run_date, max_age_days=8, log=print):
    p = _p(cache_dir, cfg, "meta.json")
    if not os.path.exists(p):
        return None
    meta = json.load(open(p))
    why = None
    if meta.get("package_version") != __version__:
        why = f"saved state is from v{meta.get('package_version')}"
    elif meta.get("config_hash") != config_hash(cfg):
        why = "location settings changed since the last full run"
    elif meta.get("libraries") != library_versions():
        why = f"library versions changed since the last full run ({meta.get('libraries')} -> {library_versions()})"
    elif (pd.Timestamp(run_date) - pd.Timestamp(meta["created_for_date"])).days > max_age_days:
        why = f"saved state is from {meta['created_for_date']} (older than {max_age_days} days)"
    if why:
        log(f"full run needed: {why}")
        return None
    tables = {}
    for f in os.listdir(cache_dir):
        pre = f"state_{cfg.key}_"
        if f.startswith(pre) and f.endswith(".csv.gz"):
            name = f[len(pre):-7]
            tables[name] = pd.read_csv(os.path.join(cache_dir, f), index_col=0)
    missing = [n for n in meta.get("tables", []) if n not in tables]
    if missing:      # e.g. another model version's weekly run shared this cache folder and cleared the tables
        log(f"full run needed: saved state is missing {', '.join(missing)}")
        return None
    return dict(meta=meta, tables=tables)
