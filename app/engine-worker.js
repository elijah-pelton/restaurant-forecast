// Runs the forecasting engine inside the visitor's browser (Pyodide = Python compiled to WebAssembly).
// Nothing in here sends sales data anywhere: the only network calls are the Python libraries (from the jsDelivr CDN), the engine
// code (engine.zip, same site) and weather by map position (Open-Meteo, or the site's saved-weather service).
const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.29.3/full/';
importScripts(PYODIDE + 'pyodide.js');

let py = null;          // set only once everything below has loaded
let booting = null;     // the one boot in progress, shared by every message that arrives meanwhile
const post = (type, data = {}) => postMessage({ type, ...data });

function boot() {
  if (py) return Promise.resolve(py);
  if (!booting) booting = loadAll().then((p) => { py = p; return p; }, (err) => { booting = null; throw err; });
  return booting;
}

async function loadAll() {
  post('stage', { stage: 'boot' });
  const py = await loadPyodide({ indexURL: PYODIDE });
  post('stage', { stage: 'libraries' });
  await py.loadPackage(['numpy', 'pandas', 'lightgbm', 'scipy', 'scikit-learn', 'joblib', 'python-dateutil', 'requests', 'micropip']);
  await py.pyimport('micropip').install(['holidays==0.109', 'pyodide-http']);
  const r = await fetch(new URL('engine.zip', self.location.href));
  if (!r.ok) throw new Error(`engine.zip: HTTP ${r.status}`);
  const zip = await r.arrayBuffer();
  py.unpackArchive(zip, 'zip', { extractDir: '/engine' });
  py.runPython(`
import sys, os, json
sys.path.insert(0, '/engine')
import pyodide_http; pyodide_http.patch_all()
`);
  return py;
}

onmessage = async (e) => {
  const msg = e.data;
  try {
    try { await boot(); } catch (err) {
      post('error', { init: true, message: String(err && err.message || err).slice(-2500) });
      return;
    }
    if (msg.type === 'boot') { post('ready'); return; }
    if (msg.type === 'check') {
      // files: [{name, bytes (Uint8Array)}]; zips are unpacked here
      py.runPython(`import shutil, os\nshutil.rmtree('/data', ignore_errors=True)\nos.makedirs('/data/in', exist_ok=True)`);
      for (const f of msg.files) {
        const safe = f.name.replace(/[^A-Za-z0-9._-]/g, '_');
        if (/\.zip$/i.test(safe)) py.unpackArchive(f.bytes.buffer, 'zip', { extractDir: '/data/in' });
        else py.FS.writeFile('/data/in/' + safe, f.bytes);
      }
      if (msg.specialDates) py.FS.writeFile('/data/special_dates.csv', msg.specialDates);
      py.runPython(`os.makedirs('/cache', exist_ok=True)`);
      for (const f of msg.weatherFiles || []) py.FS.writeFile('/cache/' + f.name.replace(/[^A-Za-z0-9._-]/g, '_'), f.bytes);
      py.globals.set('TODAY', msg.today);
      const out = py.runPython(`
import json
from restaurant_forecast.data import load_export
from restaurant_forecast.quality import check, describe
from restaurant_forecast.config import LocationConfig
def _chk():
    try:
        raw = load_export('/data/in')
    except FileNotFoundError:
        return dict(ok=False, missing=['date', 'net_sales', 'checks'])
    d = describe(raw, TODAY)
    rep = check(raw, LocationConfig(key='x', name='x', city='x', latitude=0, longitude=0), TODAY)
    n_sd = 0
    if os.path.exists('/data/special_dates.csv'):
        import pandas as pd
        n_sd = len(pd.read_csv('/data/special_dates.csv'))
    return dict(ok=True, describe=d, report=rep, special_rows=n_sd)
json.dumps(_chk(), default=str)
`);
      post('checked', { result: JSON.parse(out) });
      return;
    }
    if (msg.type !== 'run') return;
    if (msg.weatherProxy) py.runPython(`os.environ['FORECAST_WEATHER_PROXY'] = ${JSON.stringify(msg.weatherProxy)}`);
    py.runPython(`os.environ['OPEN_METEO_TIMEOUT_S'] = '45'; os.environ['OPEN_METEO_RETRIES'] = '2'`);
    // the made-up demo restaurant ships with all the weather it needs, so it never waits on the network
    py.runPython(`os.environ['FORECAST_WEATHER_OFFLINE'] = ${JSON.stringify(msg.offlineWeather ? '1' : '0')}`);
    py.globals.set('SETTINGS_JSON', JSON.stringify(msg.settings));
    py.globals.set('OPTIONS_JSON', JSON.stringify(msg.options || {}));
    py.globals.set('js_post', (type, payload) => post(type, JSON.parse(payload)));
    const out = py.runPython(`
import json, dataclasses, importlib
import pandas as pd
import restaurant_forecast.weather as W
importlib.reload(W)                      # picks up FORECAST_WEATHER_PROXY
import restaurant_forecast.pipeline as PL
importlib.reload(PL)
from restaurant_forecast.config import LocationConfig
from restaurant_forecast.quality import DataQualityError
from restaurant_forecast.data import load_export
from restaurant_forecast.model import wape

s = json.loads(SETTINGS_JSON); o = json.loads(OPTIONS_JSON)
if os.path.exists('/data/special_dates.csv'):
    s['special_dates_csv'] = '/data/special_dates.csv'
for k in ('closed_holidays',):
    if k in s: s[k] = tuple(s[k])
cfg = LocationConfig(**s)

def prog(stage, **info):
    js_post('stage', json.dumps(dict(stage=stage, info=json.loads(json.dumps(info, default=str)))))

def num(x):
    try:
        return None if pd.isna(x) else round(float(x), 2)
    except Exception:
        return None

def result():
    raw = load_export('/data/in')
    d = raw['daily'].sort_values('business_date')
    span = (d.business_date.max() - d.business_date.min()).days + 1
    bt_days = int(max(28, min(o.get('backtest_days', 182), span - 150)))
    try:
        res = PL.run('/data/in', cfg, out_dir='/data/out', cache_dir='/cache', mode='full', n_jobs=1,
                     backtest_days=bt_days if o.get('full') else 28, backtest_step=o.get('backtest_step', 4) if o.get('full') else 7,
                     breakdowns=bool(o.get('full')), items=False, intraday=False, today=o.get('today'),
                     max_staleness_days=None, log=lambda *a: None, progress=prog)
    except DataQualityError as e:
        return dict(ok=False, kind='data', report=e.report)
    fc = res['forecast']
    days = []
    for dt, r in fc.iterrows():
        row = dict(date=str(dt.date()), closed=bool(r.get('closed', False)))
        for c in ('net_sales', 'net_sales_low80', 'net_sales_high80', 'checks', 'checks_low80', 'checks_high80', 'labor_hours'):
            if c in fc: row[c] = num(r[c])
        row['dayparts'] = {c.split('_')[1]: num(r[c]) for c in fc.columns if c.startswith('daypart_') and c.endswith('_net_sales')}
        row['weather'] = r.get('weather_basis') if 'weather_basis' in fc else None
        days.append(row)
    acc = res['accuracy']
    sw = res['manifest']['schedule_window']
    def pick(target, window, method):
        g = acc[(acc.target == target) & (acc.window.str.startswith(window)) & (acc.method == method)]
        return None if g.empty else num(g.wape_pct.iloc[0])
    proof = {}
    for t in ('net_sales', 'checks'):
        proof[t] = dict(week1=dict(model=pick(t, 'days 1-7', 'model'), naive=pick(t, 'days 1-7', 'naive_4wk')),
                        sched=dict(model=pick(t, f'days {sw[0]}-{sw[1]}', 'model'), naive=pick(t, f'days {sw[0]}-{sw[1]}', 'naive_4wk')),
                        coverage=pick(t, '80% range', 'model'))
    if 'labor_hours' in set(acc.target):
        proof['labor_hours'] = dict(sched=dict(model=pick('labor_hours', f'days {sw[0]}-{sw[1]}', 'model')))
    m = res['manifest']
    return dict(ok=True, full=bool(o.get('full')), days=days, proof=proof,
                checks=m['data_checks'], weather_warning=m['weather_warning'], calendar_warning=m['calendar_warning'],
                first=m['data_first_date'], last=m['data_last_date'], n_training_days=m['n_training_days'],
                excluded=m['excluded_days'], backtest=dict(days=bt_days if o.get('full') else 28, starts=len(res['backtest']['net_sales'].origin.unique())),
                special_inputs=m['event_features_used'], version=m['package_version'], forecast_csv=open(f'/data/out/{cfg.key}_forecast_daily.csv').read())

json.dumps(result(), default=str)
`);
    post('result', { result: JSON.parse(out) });
  } catch (err) {
    post('error', { message: String(err && err.message || err).slice(-2500) });
  }
};
