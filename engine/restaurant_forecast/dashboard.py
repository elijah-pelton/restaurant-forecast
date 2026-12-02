"""Self-contained interactive HTML dashboard (works offline; plotly embedded once)."""
import html
import os

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

CREAM = "#FBF6EC"; INK = "#2B2420"; MUST = "#D99A1E"; RED = "#A8352B"; RYE = "#7A5634"; GREY = "#9A8F84"; BLUE = "#3A6EA5"
JOBP = {"Cook": "#7A1F17", "Cashier": "#B5452F", "Server": "#D9826A", "Host": "#EDBBA8", "Manager": "#5B5B5B"}
EVENT_LABELS = {}   # optional pretty names: feature -> label


def _div(f, first=False):
    f.update_layout(paper_bgcolor="white", plot_bgcolor="white", font=dict(family="Georgia, serif", color=INK, size=13))
    return pio.to_html(f, full_html=False, include_plotlyjs=("inline" if first else False),
                       config={"displaylogo": False, "responsive": True})


def _icon(r):
    if r.snow_in >= 0.2: return "❄️"
    if r.precip_in >= 0.2: return "🌧️"
    if r.precip_in >= 0.04: return "🌦️"
    return "☀️" if r.weather_basis == "weather forecast" else "·"


def _money(x):
    return "—" if pd.isna(x) else f"${x:,.0f}"


def write_dashboard(res, cfg, out_dir, event_notes=None):
    fc = res["forecast"].copy(); acc = res["accuracy"]; man = res["manifest"]; HP = res["hourly"]
    fc["lbl"] = fc.index.strftime("%a %b %-d"); fc["wx"] = [_icon(r) for _, r in fc.iterrows()]
    ev_cols = [c for c in fc.columns if c.startswith("event_")]
    fc["events"] = [", ".join(EVENT_LABELS.get(c[6:], c[6:].replace("_", " ")) for c in ev_cols if r[c] > 0) for _, r in fc.iterrows()]
    op = fc[~fc.closed]
    jobs = [j for j in JOBP if f"hours_{j.lower()}" in fc]
    sw = cfg.schedule_window
    sched = fc[fc.h.between(*sw)]; order_day = fc[fc.h == cfg.order_horizon].iloc[0]
    wk1 = fc[fc.h.between(1, 7)]

    def A(t, w, m="model"):
        r = acc[(acc.target == t) & (acc.window == w) & (acc.method == m)]
        return float(r.wape_pct.iloc[0]) if len(r) else np.nan
    wa = f"days {sw[0]}-{sw[1]} (schedule)"; wo = f"day {cfg.order_horizon} (ordering)"

    # fig 1: horizon chart
    f1 = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.72, 0.28], vertical_spacing=0.06,
                       specs=[[{"secondary_y": True}], [{}]])
    colors = [MUST if d.day_of_week >= 5 else RYE for d in fc.index]
    f1.add_bar(x=fc.lbl, y=fc.net_sales, name="Net sales forecast", marker_color=colors,
               error_y=dict(type="data", symmetric=False, array=fc.net_sales_high80 - fc.net_sales,
                            arrayminus=fc.net_sales - fc.net_sales_low80, color=INK, thickness=1.2, width=4),
               customdata=np.c_[fc.net_sales_low80, fc.net_sales_high80, fc.checks, fc.avg_check.fillna(0)],
               hovertemplate="<b>%{x}</b><br>Sales $%{y:,.0f}<br>Likely $%{customdata[0]:,.0f}–$%{customdata[1]:,.0f}"
                             "<br>Checks %{customdata[2]:.0f} · Avg check $%{customdata[3]:.2f}<extra></extra>", row=1, col=1)
    f1.add_scatter(x=fc.lbl, y=fc.checks, name="Checks forecast", mode="lines+markers", line=dict(color=BLUE, width=3),
                   hovertemplate="%{x}: %{y:.0f} checks<extra></extra>", row=1, col=1, secondary_y=True)
    f1.add_bar(x=fc.lbl, y=fc.labor_hours, name="Labor hours", marker_color=RED, opacity=.85,
               hovertemplate="%{x}: %{y:.0f} labor hrs<extra></extra>", row=2, col=1)
    f1.add_vrect(x0=fc.lbl.iloc[sw[0] - 1], x1=fc.lbl.iloc[sw[1] - 1], fillcolor=BLUE, opacity=0.07, line_width=0,
                 annotation_text="schedule week", annotation_position="top left", row=1, col=1)
    f1.add_vline(x=order_day.lbl, line_dash="dot", line_color=RED, row=1, col=1)
    f1.add_annotation(x=order_day.lbl, y=0.02, yref="paper", text="order day", showarrow=False, font=dict(color=RED, size=11), xshift=-30)
    for _, r in fc.iterrows():
        f1.add_annotation(x=r.lbl, y=1.0, yref="paper", yshift=18, showarrow=False,
                          text=f"{r.wx}<br><span style='font-size:10px'>{r.temp_high_F:.0f}°/{r.temp_low_F:.0f}°</span>")
    f1.update_yaxes(title_text="Net sales ($)", tickprefix="$", tickformat=",.0f", row=1, col=1, secondary_y=False, gridcolor="#EADFCB")
    f1.update_yaxes(title_text="Checks", row=1, col=1, secondary_y=True, showgrid=False, rangemode="tozero")
    f1.update_yaxes(title_text="Labor hrs", row=2, col=1, gridcolor="#EADFCB")
    f1.update_layout(height=640, margin=dict(t=90, l=60, r=60, b=40), legend=dict(orientation="h", y=-0.08), bargap=.25)

    f2 = go.Figure()
    for j in jobs:
        f2.add_bar(x=op.lbl, y=op[f"hours_{j.lower()}"], name=j, marker_color=JOBP[j], hovertemplate=f"{j}: " + "%{y:.1f} hrs<extra></extra>")
    f2.update_layout(barmode="stack", height=380, yaxis_title="Hours", margin=dict(t=20, l=60, r=20, b=40), legend=dict(orientation="h", y=-0.2))

    days = list(sched.index[~sched.closed]); hrs = list(range(6, 23))
    tot = HP["total_staff"] if "total_staff" in HP else HP.sum(axis=1)
    Z = np.array([[tot.get((d, h), 0) for h in hrs] for d in days]); Zc = np.array([[HP.checks.get((d, h), 0) for h in hrs] for d in days])
    f3 = go.Figure(go.Heatmap(z=Z, x=[f"{h % 12 or 12}{'a' if h < 12 else 'p'}" for h in hrs], y=[d.strftime("%a %b %-d") for d in days],
                              colorscale=[[0, "#FBF6EC"], [.35, "#F1C66B"], [.7, "#D07A2B"], [1, "#8E2A22"]],
                              text=np.round(Z).astype(int), texttemplate="%{text}", customdata=np.round(Zc),
                              hovertemplate="%{y} %{x}<br>Staff on clock ≈ %{z:.1f}<br>Checks ≈ %{customdata:.0f}<extra></extra>",
                              colorbar=dict(title="Staff")))
    f3.update_layout(height=360, margin=dict(t=20, l=90, r=20, b=40), yaxis=dict(autorange="reversed"))

    bs = res["backtest"]["net_sales"]; bs = bs[bs.h.between(*sw)].groupby("date").agg(y=("y", "first"), f=("model", "mean"))
    f4 = go.Figure()
    f4.add_scatter(x=bs.index, y=bs.y, name="Actual", mode="lines", line=dict(color=INK, width=1.3))
    f4.add_scatter(x=bs.index, y=bs.f, name=f"Forecast made {sw[0]}–{sw[1]} days ahead", mode="lines", line=dict(color=MUST, width=2))
    f4.update_layout(height=340, yaxis=dict(tickprefix="$", tickformat=",.0f", title="Daily net sales"), margin=dict(t=20, l=70, r=20, b=40),
                     legend=dict(orientation="h", y=-0.18), hovermode="x unified")
    byh = res["accuracy_by_h"]
    f5 = make_subplots(rows=1, cols=2, subplot_titles=("Net sales", "Checks"), shared_yaxes=True)
    for c, t in enumerate(["net_sales", "checks"], 1):
        e = byh.loc[t]
        f5.add_bar(x=e.index, y=e["naive_4wk"], name="Rule of thumb (avg of last 4 same weekdays)", marker_color=GREY, showlegend=c == 1, row=1, col=c)
        if "trimmed_6wk" in e:
            f5.add_bar(x=e.index, y=e["trimmed_6wk"], name="6-week trimmed average", marker_color=BLUE, opacity=.55, showlegend=c == 1, row=1, col=c)
        f5.add_bar(x=e.index, y=e["model"], name="Forecast model", marker_color=MUST, showlegend=c == 1, row=1, col=c)
    f5.update_yaxes(title_text="Typical miss (%)", row=1, col=1); f5.update_xaxes(title_text="Days ahead")
    f5.update_layout(height=340, margin=dict(t=40, l=60, r=20, b=40), legend=dict(orientation="h", y=-0.3))

    # ---- channels & dayparts (schedule week)
    def _bd(prefix, names, metric):
        cols = [f"{prefix}_{n}_{metric}" for n in names if f"{prefix}_{n}_{metric}" in fc]
        return cols
    from .data import CHANNELS, DAYPARTS
    bd_html = ""
    bda = res.get("breakdown_accuracy")
    for prefix, names, title in [("channel", CHANNELS, "Channel"), ("daypart", list(DAYPARTS), "Daypart")]:
        cs_ = _bd(prefix, names, "net_sales"); cc_ = _bd(prefix, names, "checks")
        if not cs_:
            continue
        hdr = "".join(f"<th class='num'>{n.replace('_', ' ').title()}</th>" for n in names if f"{prefix}_{n}_net_sales" in fc)
        body = ""
        for d, r in sched.iterrows():
            if r.closed:
                continue
            body += f"<tr><td><b>{r.lbl}</b></td>" + "".join(
                f"<td class='num'>{_money(r[s])}<br><span class='sub'>{r[c]:.0f} chk</span></td>" for s, c in zip(cs_, cc_)) + "</tr>"
        accrow = ""
        if bda is not None and len(bda):
            g = bda[(bda.group == prefix) & (bda.window == wa)]
            cells = []
            for n in names:
                x = g[g.series == f"{prefix}:{n}:net_sales"]
                cells.append(f"<td class='num sub'>{x.wape_pct.iloc[0]:.0f}% miss<br>{'model' if x.method_used.iloc[0] == 'model' else 'wkday avg'}</td>" if len(x) else "<td></td>")
            accrow = "<tr><td class='sub'>typical miss (sched. week), method</td>" + "".join(cells) + "</tr>"
        bd_html += f"<div class='card'><h2>{title} forecast · schedule week</h2><table><tr><th>Date</th>{hdr}</tr>{body}{accrow}</table></div>"

    # ---- items
    items_html = ""
    io = res.get("item_order")
    if io is not None and len(io):
        top = io.head(30)
        rows_i = "".join(f"<tr><td>{html.escape(str(i))}</td><td class='sub'>{html.escape(str(r.category))}</td><td class='num'>{r.forecast_units:.0f}</td>"
                         f"<td class='num'>{r.safety_units:.0f}</td><td class='num'><b>{r.order_qty:.0f}</b></td>"
                         f"<td class='num'>{r.wape_pct:.0f}%</td><td class='num sub'>{r.naive_wape_pct:.0f}%</td></tr>" for i, r in top.iterrows())
        items_html = (f"<div class='card'><h2>Order sheet · {io.attrs.get('window_start')} → {io.attrs.get('window_end')}</h2>"
                      f"<p class='lead'>Units for the 7 days starting at your {cfg.order_horizon}-day ordering lead time. Order qty = forecast + safety stock "
                      f"sized from this item's real past misses ({int(100 * io.attrs.get('service_level', .9))}% chance of not running out). "
                      f"Top 30 of {len(io)} items shown; full list in the CSV. Menu items, not ingredients — a recipe map turns these into pounds and loaves.</p>"
                      f"<table><tr><th>Item</th><th>Category</th><th class='num'>Forecast</th><th class='num'>Safety</th><th class='num'>Order qty</th>"
                      f"<th class='num'>Daily miss</th><th class='num'>Rule of thumb</th></tr>{rows_i}</table></div>")

    # ---- tracker
    tr_html = ""
    T = res.get("tracker")
    if T is not None and len(T):
        t = T[(T.metric == "net_sales")].pivot_table(index="date", columns="h", values=["forecast", "error_pct"]).sort_index(ascending=False).head(14)
        act = T[T.metric == "net_sales"].groupby("date").actual.first()
        al = T[T.metric == "net_sales"].groupby("date").alert.any()
        src = "backtest replay" if (T.source == "backtest").all() else "saved forecasts"
        hs = sorted(T.h.unique())
        rows_t = ""
        for d in t.index:
            rows_t += f"<tr class='{'closed' if False else ''}'><td><b>{pd.Timestamp(d).strftime('%a %b %-d')}</b></td><td class='num'>{_money(act[d])}</td>" + "".join(
                f"<td class='num'>{_money(t.at[d, ('forecast', h)]) if ('forecast', h) in t else '—'}<br><span class='sub'>{t.at[d, ('error_pct', h)]:+.0f}%</span></td>"
                if ('forecast', h) in t and pd.notna(t.at[d, ('forecast', h)]) else "<td class='num'>—</td>" for h in hs) + f"<td>{'⚠' if al[d] else ''}</td></tr>"
        tr_html = (f"<div class='card'><h2>Forecast vs actual · last 2 weeks</h2><p class='lead'>What the forecast said 1, {cfg.order_horizon} and 14 days ahead, "
                   f"vs what happened ({src}; becomes live history as runs accumulate). ⚠ = miss more than twice the usual for that lead time.</p>"
                   f"<table><tr><th>Date</th><th class='num'>Actual</th>" + "".join(f"<th class='num'>{h} day{'s' if h > 1 else ''} ahead</th>" for h in hs)
                   + f"<th></th></tr>{rows_t}</table></div>")

    rows = ""
    for d, r in fc.iterrows():
        cls = "closed" if r.closed else ("sched" if sw[0] <= r.h <= sw[1] else ("wknd" if d.day_of_week >= 5 else ""))
        wx = f"{r.wx} {r.temp_high_F:.0f}°/{r.temp_low_F:.0f}°" + ("" if r.weather_basis == "weather forecast" else "<br><span class='sub'>seasonal normal</span>")
        note = "Closed" if r.closed else ("; ".join(x for x in [r.events, "post-Thanksgiving adj." if r.holiday_adjusted else ""] if x))
        hrs_cells = "".join(f"<td class='num'>{0 if r.closed else r[f'hours_{j.lower()}']:.0f}</td>" for j in jobs)
        rows += (f"<tr class='{cls}'><td>{r.h}</td><td><b>{r.lbl}</b></td><td class='wx'>{wx}</td>"
                 f"<td class='num'>{'—' if r.closed else _money(r.net_sales)}<br><span class='sub'>{'' if r.closed else _money(r.net_sales_low80) + '–' + _money(r.net_sales_high80)}</span></td>"
                 f"<td class='num'>{'—' if r.closed else f'{r.checks:.0f}'}</td><td class='num'>{'—' if r.closed else f'${r.avg_check:.2f}'}</td>"
                 f"{hrs_cells}<td class='num'><b>{r.labor_hours:.0f}</b></td><td class='num'>{_money(r.get('wage_dollars', np.nan))}</td>"
                 f"<td class='num'>{'—' if r.closed or pd.isna(r.get('wage_pct_of_sales')) else f'{r.wage_pct_of_sales:.1f}%'}</td>"
                 f"<td class='sub'>{html.escape(note)}</td></tr>")
    jh = "".join(f"<th class='num'>{j[:4]}</th>" for j in jobs)
    loaded = sched.get("loaded_labor_dollars_est", pd.Series(dtype=float)).sum()
    drift = man["accuracy_drift"]
    drift_txt = "; ".join(f"{t.replace('_', ' ')}: last 8 wks {v['recent_wape']}% vs {v['overall_wape']}% overall" + (" ⚠ CHECK" if v["flag"] else " ✓")
                          for t, v in drift.items())
    ev_txt = html.escape(man.get("event_decision", "") + ((" — using: " + ", ".join(man["event_features_used"])) if man.get("event_features_used") else ""))
    if man.get("weather_warning"):
        ev_txt += "<br><b>Weather warning:</b> " + html.escape(man["weather_warning"])
    if man.get("calendar_warning"):
        ev_txt += "<br><b>Calendar warning:</b> " + html.escape(man["calendar_warning"])
    dq = man.get("data_checks") or []
    ev_txt += "<br><b>Data checks:</b> " + (html.escape("; ".join(f"{r['level']} {r['check']}: {r['detail']}" for r in dq)) if dq else "all passed ✓")
    ev_txt += (f"<br><b>Run:</b> {man.get('run_scope', '')} scope in {man.get('duration_seconds', '?')} s "
               f"(settings from full run for {man.get('state_from', '')}) · model {html.escape(str(man.get('model_tag', '')))} · "
               f"weather = {'archived/live forecasts' if man.get('weather_mode') == 'forecast' else man.get('weather_mode')}")
    css = f"""body{{margin:0;background:{CREAM};color:{INK};font-family:Georgia,serif}}
.hero{{background:linear-gradient(120deg,#2B2420,#4A3526 60%,#7A5634);color:#FBF6EC;padding:34px 48px 56px}}
.hero h1{{margin:0;font-size:32px}} .hero h1 span{{color:{MUST}}} .hero p{{margin:6px 0 0;opacity:.85;font-size:14px}}
.wrap{{max-width:1280px;margin:0 auto;padding:0 32px 60px}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:-40px 0 24px}}
.kpi{{background:white;border-radius:14px;padding:16px 20px;box-shadow:0 6px 18px rgba(43,36,32,.12);border-top:5px solid {MUST}}}
.kpi:nth-child(2){{border-color:{BLUE}}} .kpi:nth-child(3){{border-color:{RED}}} .kpi:nth-child(4){{border-color:{RYE}}}
.kpi .v{{font-size:27px;font-weight:bold;margin:4px 0}} .kpi .l{{font-size:11px;text-transform:uppercase;letter-spacing:1.2px;color:{GREY};font-family:Helvetica,Arial,sans-serif}}
.kpi .s{{font-size:12.5px;color:#5d534b}}
.card{{background:white;border-radius:14px;padding:20px 24px;margin:0 0 22px;box-shadow:0 3px 10px rgba(43,36,32,.07)}}
.card h2{{margin:0 0 4px;font-size:20px}} .lead{{margin:0 0 10px;color:#5d534b;font-size:14px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:22px}}
table{{width:100%;border-collapse:collapse;font-size:13px;font-family:Helvetica,Arial,sans-serif}}
th{{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:1px;color:{GREY};border-bottom:2px solid #EADFCB;padding:7px 5px}}
td{{padding:7px 5px;border-bottom:1px solid #F1E9DA;vertical-align:top}} .num{{text-align:right}}
tr.wknd{{background:#FFF8E6}} tr.sched{{background:#EEF3F9}} tr.closed{{color:#B0A69B;background:#F6F2EA}} .sub{{color:#8d8278;font-size:11px}}
.pill{{display:inline-block;background:#F3E3C0;color:#6b4a12;border-radius:20px;padding:3px 10px;font-size:12px;margin:0 6px 6px 0;font-family:Helvetica,Arial,sans-serif}}
.foot{{font-size:13px;color:#5d534b;line-height:1.55}} .foot b{{color:{INK}}} code{{font-size:12px}}"""
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>{html.escape(cfg.name)} — Demand &amp; Labor Forecast</title><style>{css}</style></head><body>
<div class="hero"><h1>{html.escape(cfg.name.split(' ')[0])} <span>{html.escape(' '.join(cfg.name.split(' ')[1:]))}</span> · {cfg.horizon_days}-Day Forecast</h1>
<p>{html.escape(cfg.city)} · Retrained {man['run_at_utc'][:10]} on POS data {man['data_first_date']} → {man['data_last_date']} ({man['n_training_days']} trading days)</p></div>
<div class="wrap"><div class="kpis">
<div class="kpi"><div class="l">Next 7 days · net sales</div><div class="v">{_money(wk1.net_sales.sum())}</div><div class="s">{wk1.checks.sum():,.0f} checks · {wk1.labor_hours.sum():,.0f} labor hrs</div></div>
<div class="kpi"><div class="l">Order day · {order_day.lbl} (day {cfg.order_horizon})</div><div class="v">{_money(order_day.net_sales)}</div><div class="s">{order_day.checks:.0f} checks · typical miss at day {cfg.order_horizon}: {A('net_sales', wo):.1f}%</div></div>
<div class="kpi"><div class="l">Schedule week · {sched.lbl.iloc[0]} – {sched.lbl.iloc[-1]}</div><div class="v">{sched.labor_hours.sum():,.0f} hrs</div><div class="s">Wages {_money(sched.get('wage_dollars', pd.Series(dtype=float)).sum())} · est. loaded {_money(loaded)}</div></div>
<div class="kpi"><div class="l">Schedule week · net sales</div><div class="v">{_money(sched.net_sales.sum())}</div><div class="s">Wages {100 * sched.get('wage_dollars', pd.Series(dtype=float)).sum() / sched.net_sales.sum():.1f}% of sales · typical miss {A('net_sales', wa):.1f}%</div></div>
</div>
<div class="card"><h2>The next {cfg.horizon_days} days</h2><p class="lead">Bars: forecast net sales, whiskers = likely range (8 of 10 days land inside). Blue line: checks. Gold = weekend. Shaded = the week you're scheduling; dotted red = the day you're ordering for. Days past {cfg.weather_forecast_days} use seasonal-normal weather.</p>{_div(f1, True)}</div>
<div class="card"><h2>Daily plan</h2><p class="lead">Blue rows = schedule week. Labor reflects how {html.escape(cfg.name.split(' ')[0])}'s has actually staffed for this volume over the last year. Wages at ${cfg.avg_hourly_wage:.2f}/hr.</p>
<table><tr><th>Day</th><th>Date</th><th>Weather</th><th class="num">Net sales</th><th class="num">Checks</th><th class="num">Avg chk</th>{jh}<th class="num">Hrs</th><th class="num">Wages</th><th class="num">Wage %</th><th>Notes</th></tr>{rows}</table></div>
<div class="grid2"><div class="card"><h2>Labor hours by job</h2>{_div(f2)}</div>
<div class="card"><h2>Schedule week, hour by hour</h2><p class="lead">Estimated staff on the clock; hover for expected checks.</p>{_div(f3)}</div></div>
<div class="card"><h2>Can you trust it?</h2><p class="lead">For the past year, the model was retrained from each start date using only data up to that day, then scored on what actually happened.</p>
<span class="pill">Schedule week (days {sw[0]}–{sw[1]}): sales {A('net_sales', wa):.1f}% off vs {A('net_sales', wa, 'naive_4wk'):.1f}% rule of thumb</span>
<span class="pill">Checks {A('checks', wa):.1f}% vs {A('checks', wa, 'naive_4wk'):.1f}%</span>
<span class="pill">Order day (day {cfg.order_horizon}): sales {A('net_sales', wo):.1f}% vs {A('net_sales', wo, 'naive_4wk'):.1f}%</span>
<span class="pill">Labor hours: {A('labor_hours', wa):.1f}% off</span>
<span class="pill">vs 6-week trimmed average (sched. week): {A('net_sales', wa):.1f}% vs {A('net_sales', wa, 'trimmed_6wk'):.1f}%</span>
{_div(f4)}{_div(f5)}</div>
{tr_html}{bd_html}{items_html}
<div class="card foot"><h2>Run record</h2>
<b>Retrained from scratch:</b> {man['trained_from_scratch']} · <b>Export fingerprint:</b> <code>{man['export_fingerprint']}</code> · <b>Package:</b> v{man['package_version']}<br>
<b>Excluded days</b> (closed / partial — not learned from): {html.escape(', '.join(f'{k} ({v})' for k, v in man['excluded_days'].items()))}<br>
<b>Accuracy drift check:</b> {html.escape(drift_txt)}<br>
<b>Local-event inputs:</b> {ev_txt}<br>
<b>Labor $:</b> {html.escape(cfg.wage_note)}. Loaded estimate uses ×{cfg.burden_multiplier} — {html.escape(cfg.burden_note)}.<br>
<b>Limits:</b> the test used observed weather for days 1–{cfg.weather_forecast_days} (real forecasts are a bit worse); one-off events (catering, closures, road work) can't be foreseen; labor mirrors past staffing, not an optimal plan.
{('<br>' + event_notes) if event_notes else ''}</div></div></body></html>"""
    p = os.path.join(out_dir, f"{cfg.key}_dashboard.html")
    with open(p, "w") as fh:
        fh.write(page)
    return p
