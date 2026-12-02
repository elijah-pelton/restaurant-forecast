// Restaurant forecast page: upload -> data check -> progress -> forecast -> honesty test -> next step.
// All forecasting happens in engine-worker.js inside this browser tab.
(() => {
  const CFG = window.FORECAST_CONFIG || {};
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const STATES = { Alabama: 'AL', Alaska: 'AK', Arizona: 'AZ', Arkansas: 'AR', California: 'CA', Colorado: 'CO', Connecticut: 'CT', Delaware: 'DE', 'District of Columbia': 'DC', Florida: 'FL', Georgia: 'GA', Hawaii: 'HI', Idaho: 'ID', Illinois: 'IL', Indiana: 'IN', Iowa: 'IA', Kansas: 'KS', Kentucky: 'KY', Louisiana: 'LA', Maine: 'ME', Maryland: 'MD', Massachusetts: 'MA', Michigan: 'MI', Minnesota: 'MN', Mississippi: 'MS', Missouri: 'MO', Montana: 'MT', Nebraska: 'NE', Nevada: 'NV', 'New Hampshire': 'NH', 'New Jersey': 'NJ', 'New Mexico': 'NM', 'New York': 'NY', 'North Carolina': 'NC', 'North Dakota': 'ND', Ohio: 'OH', Oklahoma: 'OK', Oregon: 'OR', Pennsylvania: 'PA', 'Rhode Island': 'RI', 'South Carolina': 'SC', 'South Dakota': 'SD', Tennessee: 'TN', Texas: 'TX', Utah: 'UT', Vermont: 'VT', Virginia: 'VA', Washington: 'WA', 'West Virginia': 'WV', Wisconsin: 'WI', Wyoming: 'WY' };

  // ---------- language
  let lang = 'en';
  try { lang = localStorage.getItem('fc_lang') || ((navigator.language || '').startsWith('es') ? 'es' : 'en'); } catch (e) { /* storage blocked */ }
  const T = (k, ...a) => { const v = (I18N[lang] || I18N.en)[k] ?? I18N.en[k]; return typeof v === 'function' ? v(...a) : v; };
  function applyLang() {
    document.documentElement.lang = lang;
    document.querySelectorAll('[data-i18n]').forEach((el) => { el.textContent = T(el.dataset.i18n); });
    document.querySelectorAll('[data-i18n-html]').forEach((el) => { el.innerHTML = T(el.dataset.i18nHtml); });
    $('lang').textContent = lang === 'en' ? 'ES' : 'EN';
    if (state.stagesShown) renderStages();
    if (state.check) renderCheck(state.check);
    if (state.result) renderResults(state.result);
  }
  $('lang').addEventListener('click', () => { lang = lang === 'en' ? 'es' : 'en'; try { localStorage.setItem('fc_lang', lang); } catch (e) { /* ignore */ } applyLang(); });

  const state = { files: [], special: null, place: null, check: null, result: null, final: false, stage: {}, stagesShown: false, t0: 0, testInfo: null };
  if (CFG.sourceUrl) { $('source-link').href = CFG.sourceUrl; show('source-line'); }
  if (CFG.consultUrl) $('consult-link').href = CFG.consultUrl; else $('consult-link').classList.add('hidden');

  // ---------- engine worker (starts loading right away, so it is ready when the visitor is)
  const worker = new Worker('engine-worker.js');
  let ready = false, initError = null; const waiters = [];
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === 'ready') { ready = true; waiters.splice(0).forEach((w) => w.res()); }
    else if (m.type === 'stage') onStage(m.stage, m.info || {});
    else if (m.type === 'checked') onChecked(m.result);
    else if (m.type === 'result') onResult(m.result);
    else if (m.type === 'error') (m.init ? onInitError(m.message) : onError(m.message));
  };
  // the worker script itself failed (for example the Python runtime could not be downloaded)
  worker.onerror = (e) => { e.preventDefault(); onInitError(e.message || 'engine-worker.js'); };
  worker.postMessage({ type: 'boot' });
  const whenReady = () => new Promise((res, rej) => (ready ? res() : initError ? rej(initError) : waiters.push({ res, rej })));
  // the engine could not load: free the buttons, say so in step 1, and offer a reload
  function onInitError(msg) {
    if (ready) { onError(msg); return; }
    initError = new Error(T('err_engine'));
    initError.detail = msg;
    waiters.splice(0).forEach((w) => w.rej(initError));
    showUploadError(initError);
  }
  function showUploadError(err) {
    const box = $('upload-err');
    box.textContent = err === initError ? T('err_engine') : `${T('err_generic')} ${err.message || err}`;
    if (err === initError) {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'ghost'; b.textContent = T('reload');
      b.style.marginLeft = '10px'; b.addEventListener('click', () => location.reload()); box.appendChild(b);
    }
  }

  // ---------- step 1: the agreement comes first; nothing can be loaded until it is ticked (remembered for this tab only)
  let agreed = false;
  try { agreed = sessionStorage.getItem('fc_agree') === '1'; } catch (e) { /* storage blocked */ }
  let busy = false;
  function lockInputs() {
    $('agree').checked = agreed;
    ['files', 'special', 'go', 'demo'].forEach((id) => { $(id).disabled = !agreed || busy; });
    $('drop').classList.toggle('locked', !agreed);
    $('drop').setAttribute('aria-disabled', String(!agreed));
  }
  $('agree').addEventListener('change', (e) => {
    agreed = e.target.checked;
    try { if (agreed) sessionStorage.setItem('fc_agree', '1'); else sessionStorage.removeItem('fc_agree'); } catch (err) { /* ignore */ }
    lockInputs();
  });
  lockInputs();

  // ---------- step 1: files and ZIP
  $('files').addEventListener('change', (e) => {
    state.files = Array.from(e.target.files || []);
    $('file-list').textContent = state.files.map((f) => f.name).join(', ');
  });
  $('special').addEventListener('change', async (e) => { const f = e.target.files[0]; state.special = f ? await f.text() : null; });
  const drop = $('drop');
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); if (agreed) drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => { if (!agreed) return; state.files = Array.from(e.dataTransfer.files || []); $('file-list').textContent = state.files.map((f) => f.name).join(', '); });

  async function lookupZip(zip) {
    const r = await fetch(`https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(zip)}&count=1&countryCode=US&format=json`);
    const j = await r.json();
    const p = j.results && j.results[0];
    if (!p) return null;
    return { lat: p.latitude, lon: p.longitude, tz: p.timezone || 'America/New_York', city: `${p.name}, ${STATES[p.admin1] || p.admin1 || ''}`.replace(/, $/, ''), state: STATES[p.admin1] || null };
  }

  async function readFiles(list) {
    return Promise.all(list.map(async (f) => ({ name: f.name, bytes: new Uint8Array(await f.arrayBuffer()) })));
  }

  $('go').addEventListener('click', async () => {
    $('upload-err').textContent = '';
    if (!agreed) return;
    if (!state.files.length) { $('upload-err').textContent = T('no_files'); return; }
    const zip = $('zip').value.trim();
    if (!/^\d{5}$/.test(zip)) { $('upload-err').textContent = T('zip_bad'); return; }
    busy = true; lockInputs();
    try {
      state.place = await lookupZip(zip);
      if (!state.place) { $('upload-err').textContent = T('zip_unknown'); return; }
      $('zip-place').textContent = state.place.city;
      const files = await readFiles(state.files);
      await whenReady();
      // only a special-dates file the visitor picked; the demo's own dates never reach a real run
      worker.postMessage({ type: 'check', files, specialDates: state.special, today: today() });
    } catch (err) { showUploadError(err); }
    finally { busy = false; lockInputs(); }
  });

  $('demo').addEventListener('click', async () => {
    $('upload-err').textContent = '';
    if (!agreed) return;
    busy = true; lockInputs();
    try {
      const names = ['daily_sales.csv', 'hourly_sales.csv', 'labor_hours.csv'];
      const files = await Promise.all(names.map(async (n) => ({ name: n, bytes: new Uint8Array(await (await fetch(`demo/data/${n}`)).arrayBuffer()) })));
      const demoSpecial = await (await fetch('demo/special_dates.csv')).text();
      state.place = { lat: 39.9612, lon: -82.9988, tz: 'America/New_York', city: 'Columbus, OH', state: 'OH', demo: true };
      $('zip').value = '43215'; $('zip-place').textContent = state.place.city;
      $('rname').value = 'Maple Street Sandwich Co. (made up)';
      $('file-list').textContent = '';
      // the demo ships its saved weather, so it runs fast; files are named by place, like the engine's own weather cache
      const wx = await Promise.all(['obs', 'leads', 'normals_raw', 'normals_v2'].map(async (k) => {
        const r = await fetch(`demo/weather/weather_${k}_demo.csv`);
        return r.ok ? { name: `weather_${k}_${placeKey(state.place)}.csv`, bytes: new Uint8Array(await r.arrayBuffer()) } : null;
      }));
      await whenReady();
      worker.postMessage({ type: 'check', files, specialDates: demoSpecial, weatherFiles: wx.filter(Boolean), today: state.demoToday = demoToday(files[0].bytes) });
    } catch (err) { showUploadError(err); }
    finally { busy = false; lockInputs(); }
  });

  const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  function demoToday(bytes) {   // the demo's "today" is the day after its last row, so it never looks stale
    const lines = new TextDecoder().decode(bytes).trim().split('\n');
    const d = new Date(lines[lines.length - 1].split(',')[0] + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + 1);
    return d.toISOString().slice(0, 10);
  }

  // ---------- step 2: data check
  function onChecked(res) { state.check = res; renderCheck(res); show('step-check'); $('step-check').scrollIntoView({ behavior: 'smooth' }); }
  function renderCheck(res) {
    const li = [];
    let blocking = false;
    if (!res.ok) {
      blocking = true;
      li.push(['bad', T('chk_cols', (res.missing || []).join(', '))]);
    } else {
      const d = res.describe;
      const m = Math.floor(d.months);
      if (d.months < 6) { blocking = true; li.push(['bad', T('chk_months_short', m)]); }
      else li.push(['good', `${T('chk_months', m, d.first, d.last)} ${d.months >= 12 ? T('chk_months_good') : T('chk_months_ok')}`]);
      if (d.zero_days.length) li.push(['warn', T('chk_zero', d.zero_days.length, d.zero_days.slice(0, 5).join(', ') + (d.zero_days.length > 5 ? '…' : ''))]);
      if (d.missing_days) li.push(['info', T('chk_gaps', d.missing_days)]);
      if (d.days_old > 3) li.push(['warn', T('chk_recent', d.last)]);
      if (d.has_hourly) li.push(['good', T('chk_hourly')]);
      if (d.has_labor) li.push(['good', T('chk_labor')]);
      if (res.special_rows) li.push(['good', T('chk_special', res.special_rows)]);
      for (const r of res.report || []) {
        if (r.check === 'stale data' || r.check === 'unexplained missing days') continue;   // said above in plainer words
        if (r.level === 'FAIL') blocking = true;
        li.push([r.level === 'FAIL' ? 'bad' : 'warn', `${T('chk_engine')} ${r.check}: ${r.detail}`]);
      }
    }
    $('check-list').innerHTML = li.map(([k, t]) => `<li class="${k}">${esc(t)}</li>`).join('');
    $('continue').disabled = blocking;
  }
  $('back').addEventListener('click', () => { hide('step-check'); $('step-upload').scrollIntoView({ behavior: 'smooth' }); });

  // ---------- step 3: progress
  const ORDER = ['boot', 'libraries', 'load', 'check', 'weather', 'test', 'forecast', 'breakdowns', 'labor', 'done'];
  // share of the bar each stage takes in the full run (the honesty test is most of it)
  const WEIGHT = { boot: 1, libraries: 2, load: 1, check: 1, weather: 6, test: 80, forecast: 4, breakdowns: 3, labor: 1, done: 1 };

  $('continue').addEventListener('click', () => {
    hide('step-results'); hide('step-proof'); hide('step-next');
    state.result = null; state.final = false; state.stage = {}; state.pass = 1;
    show('step-progress'); state.stagesShown = true; renderStages();
    $('step-progress').scrollIntoView({ behavior: 'smooth' });
    state.t0 = performance.now();
    runPass(false);
  });

  function settings() {
    const p = state.place;
    const name = $('rname').value.trim() || 'My restaurant';
    return { key: placeKey(p), name, city: p.city, latitude: p.lat, longitude: p.lon, timezone: p.tz, holiday_subdiv: p.state };
  }
  // weather files in the tab's cache are named by map position, so two places never share weather
  function placeKey(p) { const f = (v) => (v < 0 ? 'm' : '') + Math.abs(v).toFixed(2).replace('.', '_'); return `at_${f(p.lat)}_${f(p.lon)}`; }
  function runPass(full) {
    worker.postMessage({ type: 'run', settings: settings(), weatherProxy: CFG.weatherProxy || '', offlineWeather: !!state.place.demo,
      options: { full, backtest_days: CFG.backtestDays || 182, backtest_step: CFG.backtestStep || 4, today: state.place.demo ? state.demoToday : today() } });
  }

  let weatherTimer = null;
  function onStage(stage, info) {
    if (stage === 'test' && info.total) state.testInfo = info;
    // first pass (quick "first look") only advances the early stages; the full pass owns the bar
    const prev = state.stage[stage];
    state.stage[stage] = { at: performance.now(), info };
    if (stage === 'weather') {
      clearTimeout(weatherTimer);
      weatherTimer = setTimeout(() => { if (curStage() === 'weather' && CFG.weatherProxy) $('weather-wait').classList.remove('hidden'); }, 8000);
    } else { clearTimeout(weatherTimer); $('weather-wait').classList.add('hidden'); }
    if (!prev || stage === 'test') renderStages();
  }
  function curStage() { let c = 'boot'; for (const s of ORDER) if (state.stage[s]) c = s; return c; }
  function pct() {
    const tot = Object.values(WEIGHT).reduce((a, b) => a + b, 0);
    let p = 0;
    const cur = curStage();
    // the honesty test's count also covers the time-of-day tests that run during 'breakdowns', so it drives the bar until it ends
    const frac = state.testInfo ? Math.min(1, state.testInfo.done / Math.max(1, state.testInfo.total)) : 0;
    for (const s of ORDER) {
      if (s === 'test') { if (ORDER.indexOf(cur) >= ORDER.indexOf('test')) p += WEIGHT.test * frac; if (s === cur) break; continue; }
      if (s === cur) break;
      if (state.stage[s] || ORDER.indexOf(s) < ORDER.indexOf(cur)) p += WEIGHT[s];
    }
    if (state.final) return 100;
    return Math.min(99, Math.round((100 * p) / tot));
  }
  function renderStages() {
    const cur = curStage();
    $('stages').innerHTML = ORDER.filter((s) => s !== 'done').map((s) => {
      const [h, d] = T('st_' + s);
      const i = ORDER.indexOf(s), ci = ORDER.indexOf(cur);
      const status = state.final || i < ci ? 'done' : i === ci ? 'now' : 'todo';
      let extra = '';
      if (s === 'test' && state.testInfo && status !== 'todo') extra = ` <span class="count">${state.testInfo.done} / ${state.testInfo.total}</span>`;
      return `<li class="${status}"><b>${esc(h)}</b>${extra}<span>${esc(d)}</span></li>`;
    }).join('');
    const p = pct();
    $('bar-fill').style.width = p + '%'; $('bar').setAttribute('aria-valuenow', p); $('bar-pct').textContent = p + '%';
    const el = (performance.now() - state.t0) / 1000;
    if (state.final) $('bar-eta').textContent = '';
    else if ((cur === 'test' || cur === 'breakdowns') && state.testInfo && state.testInfo.done > 3 && state.testInfo.done < state.testInfo.total) {
      const t = state.stage.test; const since = (performance.now() - (state.testStart || t.at)) / 1000;
      state.testStart = state.testStart || t.at;
      const per = since / state.testInfo.done; const left = per * (state.testInfo.total - state.testInfo.done) * 1.1;
      $('bar-eta').textContent = T('eta_left', Math.round(left / 60));
    } else $('bar-eta').textContent = el > 2 ? T('eta_start') : '';
  }

  $('notify').addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = $('notify-email').value.trim();
    if (!email || !CFG.notifyUrl) return;
    try {
      const r = await fetch(CFG.notifyUrl, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email, lat: state.place.lat, lon: state.place.lon, lang }) });
      $('notify-msg').textContent = r.ok ? T('notify_ok') : T('notify_fail');
    } catch (err) { $('notify-msg').textContent = T('notify_fail'); }
  });
  if (!CFG.notifyUrl) $('notify').classList.add('hidden');

  // ---------- results
  function onResult(res) {
    if (!res.ok) { onError(res.report ? res.report.map((r) => `${r.check}: ${r.detail}`).join('; ') : 'data'); return; }
    state.result = res;
    if (!res.full) {
      renderResults(res);
      show('step-results');
      state.stage = { boot: state.stage.boot, libraries: state.stage.libraries, load: state.stage.load, check: state.stage.check, weather: state.stage.weather };
      state.testStart = null; state.testInfo = null;
      renderStages();
      runPass(true);
    } else {
      state.final = true; renderStages(); renderResults(res); renderProof(res);
      show('step-proof'); show('step-next');
    }
  }
  function onError(msg) {
    if ($('step-progress').classList.contains('hidden')) { showUploadError(new Error(String(msg).trim().split('\n').pop())); return; }
    const net = /NetworkError|Failed to load|unreachable/i.test(String(msg));
    const lines = String(msg).trim().split('\n'); const last = lines[lines.length - 1];
    $('stages').insertAdjacentHTML('afterend', `<div class="err"><p>${esc(T(net ? 'err_network' : 'err_generic'))}</p>` +
      `<details class="help"><summary>${esc(T('err_details'))}</summary><pre class="errpre">${esc(last)}</pre></details></div>`);
  }

  const money = (x) => x == null ? '—' : '$' + Math.round(x).toLocaleString(lang === 'es' ? 'es-US' : 'en-US');
  const int = (x) => x == null ? '—' : Math.round(x).toLocaleString(lang === 'es' ? 'es-US' : 'en-US');
  const dayLabel = (iso) => new Date(iso + 'T12:00:00Z').toLocaleDateString(lang === 'es' ? 'es-US' : 'en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });

  function renderResults(res) {
    $('results-status').textContent = res.full ? T('final') : T('first_look');
    $('results-status').className = 'status ' + (res.full ? 'final' : 'prelim');
    $('results-status').dataset.stamp = T('stamp');
    const open = res.days.filter((d) => !d.closed);
    const sum = (arr, k) => arr.reduce((a, d) => a + (d[k] || 0), 0);
    const next7 = res.days.slice(0, 7).filter((d) => !d.closed), sched = res.days.slice(13, 20).filter((d) => !d.closed);
    const hasLabor = open.some((d) => d.labor_hours != null);
    const k = (label, arr) => `<div class="kpi"><p class="k-l">${esc(label)}</p><p class="k-v">${money(sum(arr, 'net_sales'))}</p><p class="k-s">${esc(T('k_sales'))} · ${int(sum(arr, 'checks'))} ${esc(T('k_checks'))}${hasLabor ? ` · ${int(sum(arr, 'labor_hours'))} ${esc(T('k_labor'))}` : ''}</p></div>`;
    $('kpis').innerHTML = k(T('k_next7'), next7) + k(T('k_sched'), sched);
    drawChart(res.days);
    const head = `<tr><th>${esc(T('th_day'))}</th><th class="n">${esc(T('th_sales'))}</th><th class="n">${esc(T('th_range'))}</th><th class="n">${esc(T('th_checks'))}</th>${hasLabor ? `<th class="n">${esc(T('th_labor'))}</th>` : ''}</tr>`;
    const rows = res.days.map((d, i) => `<tr class="${i >= 13 && i <= 19 ? 'sched' : ''}"><td>${esc(dayLabel(d.date))}</td>${d.closed ? `<td class="n" colspan="${hasLabor ? 4 : 3}">${esc(T('closed'))}</td>` :
      `<td class="n">${money(d.net_sales)}</td><td class="n muted">${money(d.net_sales_low80)}–${money(d.net_sales_high80)}</td><td class="n">${int(d.checks)}</td>${hasLabor ? `<td class="n">${d.labor_hours == null ? '—' : d.labor_hours.toFixed(0)}</td>` : ''}`}</tr>`).join('');
    $('table').innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
    renderDayparts(res.days);
    if (res.weather_warning && !state.place.demo) $('results-status').textContent += ` ${T('weather_note')} ${res.weather_warning}`;
  }

  // Breakfast / lunch / afternoon / dinner for the next 7 days (only when hourly sales were uploaded).
  function renderDayparts(days) {
    const parts = ['breakfast', 'lunch', 'afternoon', 'dinner'];
    const wk = days.slice(0, 7).filter((d) => !d.closed);
    const has = wk.some((d) => d.dayparts && Object.keys(d.dayparts).length);
    $('dayparts').classList.toggle('hidden', !has);
    if (!has) return;
    const cols = parts.filter((p) => wk.some((d) => d.dayparts[p] != null));
    const head = `<tr><th>${esc(T('th_day'))}</th>${cols.map((p) => `<th class="n">${esc(T('dp_' + p))}</th>`).join('')}</tr>`;
    const rows = wk.map((d) => `<tr><td>${esc(dayLabel(d.date))}</td>${cols.map((p) => `<td class="n">${d.dayparts[p] == null ? '—' : money(d.dayparts[p])}</td>`).join('')}</tr>`).join('');
    $('dp-table').innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
  }

  function drawChart(days) {
    const narrow = window.innerWidth < 600;   // phones: bigger axis text, fewer date labels
    const svg = $('chart'); const W = 720, H = narrow ? 420 : 260, L = narrow ? 104 : 56, R = 12, Tm = 12, B = narrow ? 48 : 34;
    svg.classList.toggle('narrow', narrow);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    const vals = days.flatMap((d) => [d.net_sales_high80 || 0, d.net_sales || 0]);
    const max = Math.max(1, ...vals) * 1.08;
    const x = (i) => L + (i + 0.5) * ((W - L - R) / days.length);
    const y = (v) => Tm + (H - Tm - B) * (1 - v / max);
    const bw = (W - L - R) / days.length;
    let g = '';
    for (let t = 0; t <= 4; t++) { const v = (max / 4) * t; g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="ax" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${money(v)}</text>`; }
    g += `<rect class="schedbg" x="${x(13) - bw / 2}" y="${Tm}" width="${bw * 7}" height="${H - Tm - B}"/>`;
    days.forEach((d, i) => {
      if (d.closed) { g += `<text class="ax" x="${x(i)}" y="${y(0) - 4}" text-anchor="middle">×</text>`; }
      else {
        g += `<rect class="band" x="${x(i) - bw * 0.32}" y="${y(d.net_sales_high80)}" width="${bw * 0.64}" height="${Math.max(1, y(d.net_sales_low80) - y(d.net_sales_high80))}" rx="3"><title>${esc(dayLabel(d.date))}: ${money(d.net_sales_low80)}–${money(d.net_sales_high80)}</title></rect>`;
        g += `<line class="pt" x1="${x(i) - bw * 0.32}" x2="${x(i) + bw * 0.32}" y1="${y(d.net_sales)}" y2="${y(d.net_sales)}"><title>${esc(dayLabel(d.date))}: ${money(d.net_sales)}</title></line>`;
      }
      if (i % (narrow ? 4 : 2) === 0) g += `<text class="ax" x="${x(i)}" y="${H - 12}" text-anchor="middle">${esc(dayLabel(d.date).replace(/^[^,\s]+,?\s*/, ''))}</text>`;
    });
    svg.innerHTML = g;
  }

  function renderProof(res) {
    const P = res.proof;
    const block = (title, o) => {
      if (!o || o.model == null || o.naive == null) return '';
      const better = Math.round((100 * (o.naive - o.model)) / o.naive);
      return `<div class="proof"><h3>${esc(title)}</h3><p>${T('proof_line', o.model.toFixed(1), o.naive.toFixed(1))}</p><p class="muted">${esc(better > 0 ? T('proof_better', better) : T('proof_worse'))}</p>
        <div class="vs"><div class="vrow"><b>${esc(T('vs_model'))}</b><span class="track"><span style="width:${Math.min(100, o.model * 4)}%" class="m"></span></span><i>${o.model.toFixed(1)}%</i></div>
        <div class="vrow"><b>${esc(T('vs_naive'))}</b><span class="track"><span style="width:${Math.min(100, o.naive * 4)}%" class="n"></span></span><i>${o.naive.toFixed(1)}%</i></div></div></div>`;
    };
    let h = block(T('proof_sales_h'), P.net_sales.sched) + block(T('proof_checks_h'), P.checks.sched) + block(T('proof_week1_h'), P.net_sales.week1);
    if (P.net_sales.coverage != null) h += `<p>${esc(T('proof_cov', Math.round(P.net_sales.coverage)))}</p>`;
    h += `<p class="muted">${esc(T('proof_basis', res.backtest.starts, res.backtest.days))}</p>`;
    $('proof').innerHTML = h;
  }

  // ---------- next step: summary, copy, send
  function summaryText() {
    const r = state.result; if (!r) return '';
    const P = r.proof; const name = $('rname').value.trim();
    const sched = r.days.slice(13, 20).filter((d) => !d.closed);
    const s = (k) => sched.reduce((a, d) => a + (d[k] || 0), 0);
    const L = [T('summary_h') + (name ? `: ${name}` : ''), `${state.place.city} · ${r.first} → ${r.last} (${r.n_training_days} days)`];
    L.push(`${T('k_sched')}: ${money(s('net_sales'))} ${T('k_sales')}, ${int(s('checks'))} ${T('k_checks')}`);
    if (P.net_sales.sched.model != null) L.push(`${T('proof_sales_h')}: ${T('vs_model')} ${P.net_sales.sched.model.toFixed(1)}% · ${T('vs_naive')} ${P.net_sales.sched.naive.toFixed(1)}%`);
    if (P.checks.sched.model != null) L.push(`${T('proof_checks_h')}: ${T('vs_model')} ${P.checks.sched.model.toFixed(1)}% · ${T('vs_naive')} ${P.checks.sched.naive.toFixed(1)}%`);
    if (P.net_sales.coverage != null) L.push(T('proof_cov', Math.round(P.net_sales.coverage)));
    L.push(`Data: ${state.check?.describe?.has_hourly ? 'hourly ✓' : 'daily only'}, ${state.check?.describe?.has_labor ? 'labor ✓' : 'no labor'}, special inputs: ${(r.special_inputs || []).join(', ') || 'none'}`);
    L.push(`Engine v${r.version}`);
    return L.join('\n');
  }
  async function copySummary() {
    try { await navigator.clipboard.writeText(summaryText()); $('copy-msg').textContent = T('copied'); }
    catch (e) { $('copy-msg').textContent = summaryText(); }
  }
  $('copy').addEventListener('click', copySummary);
  $('download').addEventListener('click', () => {
    const r = state.result; if (!r) return;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([r.forecast_csv], { type: 'text/csv' }));
    a.download = `forecast_${r.days[0].date}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });

  $('send').addEventListener('click', () => {
    if (!CFG.sendUrl) { copySummary(); if (CFG.consultUrl) window.open(CFG.consultUrl, '_blank', 'noopener'); return; }
    if ($('sendform')) { $('sendform').scrollIntoView({ behavior: 'smooth' }); return; }
    $('step-next').insertAdjacentHTML('beforeend', `<form id="sendform" class="sendform">
      <h3>${esc(T('send_h'))}</h3>
      <label class="field"><span>${esc(T('send_name'))}</span><input id="s-name" type="text" required maxlength="100" autocomplete="name"></label>
      <label class="field"><span>${esc(T('send_email'))}</span><input id="s-email" type="email" required maxlength="200" autocomplete="email"></label>
      <label class="field"><span>${esc(T('send_note'))}</span><textarea id="s-note" rows="3" maxlength="2000"></textarea></label>
      <label class="tick"><input type="checkbox" id="s-sum" checked> ${esc(T('send_inc_summary'))}</label>
      <label class="tick"><input type="checkbox" id="s-csv"> ${esc(T('send_inc_csv'))}</label>
      <input type="text" id="s-website" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">
      ${CFG.turnstileSiteKey ? `<div class="cf-turnstile" data-sitekey="${esc(CFG.turnstileSiteKey)}"></div>` : ''}
      <button class="primary" type="submit">${esc(T('send_btn'))}</button><p class="muted" id="s-msg"></p></form>`);
    if (CFG.turnstileSiteKey && !document.getElementById('ts-js')) {
      const sc = document.createElement('script'); sc.id = 'ts-js'; sc.async = true; sc.defer = true;
      sc.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js'; document.head.appendChild(sc);
    }
    $('sendform').addEventListener('submit', async (e) => {
      e.preventDefault();
      const body = { name: $('s-name').value.trim(), email: $('s-email').value.trim(), note: $('s-note').value.trim(), lang,
        summary: $('s-sum').checked ? summaryText() : '', forecastCsv: $('s-csv').checked ? state.result.forecast_csv : '', website: $('s-website').value,
        turnstileToken: ($('sendform').querySelector('[name="cf-turnstile-response"]') || {}).value || '' };
      try {
        const r = await fetch(CFG.sendUrl, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
        $('s-msg').textContent = r.ok ? T('send_ok') : T('send_fail');
      } catch (err) { $('s-msg').textContent = T('send_fail'); }
    });
  });

  // ---------- helpers
  function show(id) { $(id).classList.remove('hidden'); }
  function hide(id) { $(id).classList.add('hidden'); }
  applyLang();
})();
