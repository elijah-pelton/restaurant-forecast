"""Per-location settings. Each restaurant has one settings file (JSON); see load_settings and demo/settings.json."""
import dataclasses
import json
import os
from dataclasses import dataclass, field


@dataclass
class LocationConfig:
    key: str                      # short id used in file names, e.g. "demo"
    name: str                     # display name
    city: str
    latitude: float
    longitude: float
    timezone: str = "America/New_York"
    holiday_subdiv: str = None    # US state (two letters) for state holidays; None = federal only

    # Days the owner confirmed were closed or cut short (beyond "no POS row").
    # Closed / partial days are kept out of training and scoring.
    extra_closed_dates: list = field(default_factory=list)
    partial_days: dict = field(default_factory=dict)   # date -> reason

    # Holidays the restaurant is normally closed (federal-holiday names, plus
    # "Christmas Eve"). Future occurrences are forecast as 0.
    closed_holidays: tuple = ("Thanksgiving Day", "Christmas Day")

    # Labor
    labor_exclude_jobs: tuple = ()   # job names that are placeholders, not people (left out of labor hours)
    settle_days: int = 0                 # live POS data: don't train on the last N days (late edits can take a few days to settle)
    labor_other_jobs: tuple = ()          # small job groups folded into "Other"
    avg_hourly_wage: float = None                         # $ per hour worked, base wage only
    wage_note: str = ""
    burden_multiplier: float = None                       # PLACEHOLDER unless owner supplies the real rate
    burden_note: str = "placeholder"

    # Optional event files (CSV paths); missing files are skipped.
    special_dates_csv: str = None       # school days off, early dismissals, local events (see events.py)
    event_feature_allowlist: tuple = None   # special-date inputs the model may use (None = all)
    notes_csv: str = None               # manager notes / overrides (see notes.py)

    # Forecast design
    model_preset: str = "v0.4.0"       # model settings by version (model.MODEL_PRESETS); "v0.3.2" reproduces the previous model
    horizon_days: int = 21
    weather_forecast_days: int = 7     # use the live weather forecast this far out; normals after
    order_horizon: int = 10            # ordering lead time (days)
    schedule_window: tuple = (14, 20)  # schedule written for days 14-20 ahead


TUPLES = ("closed_holidays", "labor_exclude_jobs", "labor_other_jobs", "event_feature_allowlist", "schedule_window")
PATHS = ("special_dates_csv", "notes_csv")


def load_settings(path):
    """Read a restaurant's settings file (JSON). Relative file paths in it are taken from the settings file's folder."""
    with open(path) as f:
        d = json.load(f)
    known = {f.name for f in dataclasses.fields(LocationConfig)}
    unknown = sorted(set(d) - known - {"_comment"})
    if unknown:
        raise ValueError(f"unknown settings in {path}: {', '.join(unknown)}")
    d = {k: v for k, v in d.items() if k in known}
    for k in TUPLES:
        if d.get(k) is not None:
            d[k] = tuple(d[k])
    base = os.path.dirname(os.path.abspath(path))
    for k in PATHS:
        if d.get(k) and not os.path.isabs(d[k]):
            d[k] = os.path.join(base, d[k])
    return LocationConfig(**d)
