"""Assemble the forecasting web app into one folder the website can serve as-is.

  python tools/build_app.py [dist/forecast]

Output: index.html, app.js, app.css, i18n.js, config.js, engine-worker.js, engine.zip (the Python engine), templates/, and the
made-up demo restaurant (demo/). Static files only; no server code. Edit config.js in the output to point at the site's
send-form and saved-weather services.
"""
import os
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist", "forecast"))
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(os.path.join(ROOT, "app"), out)
    pkg = os.path.join(ROOT, "engine", "restaurant_forecast")
    with zipfile.ZipFile(os.path.join(out, "engine.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for n in sorted(os.listdir(pkg)):
            if n.endswith(".py") and n != "dashboard.py":
                z.write(os.path.join(pkg, n), f"restaurant_forecast/{n}")
    os.makedirs(os.path.join(out, "demo", "data"))
    for n in ("daily_sales.csv", "hourly_sales.csv", "labor_hours.csv"):
        shutil.copy(os.path.join(ROOT, "demo", "data", n), os.path.join(out, "demo", "data", n))
    shutil.copy(os.path.join(ROOT, "demo", "special_dates.csv"), os.path.join(out, "demo", "special_dates.csv"))
    shutil.copytree(os.path.join(ROOT, "demo", "weather"), os.path.join(out, "demo", "weather"))
    print(f"app built in {out}")


if __name__ == "__main__":
    main()
