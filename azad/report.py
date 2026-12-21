"""Offline report for one benchmark pool. All experiment strings are untrusted."""
from __future__ import annotations

from collections import defaultdict
from html import escape
import math
from statistics import median

_PALETTE = ("#00735d", "#b1451f", "#3d57b7", "#903f78", "#88650a", "#146980")
_MISSING = "—"
_CSS = """
* { box-sizing:border-box }
:root { --ink:#142622; --muted:#536460; --paper:#fbfbf7; --line:#d9e0d9;
  --green:#006953; --mono:'SFMono-Regular',Consolas,'Liberation Mono',monospace }
body { margin:0; color:var(--ink); background:var(--paper); font:15px/1.5 system-ui,sans-serif;
  font-variant-numeric:tabular-nums; overflow-wrap:anywhere }
main,header>div { width:min(1120px,92%); margin:auto }
header { background:var(--ink); color:#fafbf8; padding:17px 0 }
header>div,.row { display:flex; align-items:center; flex-wrap:wrap; gap:12px }
header strong { font:600 24px/1 system-ui,sans-serif; letter-spacing:-1px }
header small { padding-left:18px; border-left:1px solid #54645f; margin-left:6px; color:#b1e6cf }
code,.num,pre,small { font-family:var(--mono) }
small { font-size:12px; text-transform:uppercase; letter-spacing:1.3px; font-weight:600 }
aside { margin-left:auto; font:12px var(--mono); max-width:52%; color:#cedad5 }
.intro { padding:40px 0 24px }
.intro small,.accent,a { color:var(--green) }
a { text-underline-offset:3px; text-decoration-color:#8daba3 }
a:hover { text-decoration-color:currentColor }
h1,h2,h3,p { margin:0 }
h1 { letter-spacing:-.045em; font:normal clamp(42px,6vw,74px)/1.18 Georgia,serif; margin:4px auto 10px 0 }
h2 { font-size:24px; letter-spacing:-.7px; line-height:1.35; margin-right:auto }
h3 { font-size:16px; margin:0 0 10px }
p { color:var(--muted) }
.run { display:flex; flex-wrap:wrap; gap:5px 20px; color:var(--muted); font-size:14px }
.run b { color:var(--ink) }
.block { margin-bottom:34px }
.block>.row { margin-bottom:14px }
.box { border:1px solid var(--line); border-radius:9px; background:white; overflow:hidden }
.scroll { overflow-x:auto }
table { width:100%; border-collapse:collapse; text-align:left; font-size:14px }
th,td { padding:13px 16px; border-bottom:1px solid var(--line); line-height:1.4; vertical-align:middle }
th { background:#eef1eb; white-space:nowrap; color:var(--muted); font-weight:600; font-size:12px }
td { max-width:280px; min-width:90px }
td.rank { min-width:42px; text-align:center; color:var(--muted) }
td:nth-child(2) { min-width:148px }
tbody tr:last-child td { border-bottom:0 }
tbody tr:hover { background:#f5faf6 }
td i { display:block; font:12px/1.45 system-ui; color:var(--muted); margin-top:3px }
.num { text-align:right; white-space:nowrap; font-size:13px }
.elo { font-size:18px; font-weight:bold; color:var(--green) }
.fine { font-size:13px; margin-top:9px; color:var(--muted); line-height:1.55 }
.error { color:#963820 }
.notice { margin:0 0 20px; border-left:3px solid currentColor; padding:6px 16px; background:#fff4e9 }
.switch { display:flex; align-items:center; gap:8px; flex-wrap:wrap }
.switch>h2 { padding-right:20px }
.switch>input { position:absolute; opacity:0; width:1px; height:1px }
.switch>label { padding:7px 15px; border-radius:20px; background:white; border:1px solid var(--line);
  font-size:14px; font-weight:600; cursor:pointer }
.switch>input:focus-visible+label { outline:3px solid #5487b7; outline-offset:1px }
.switch>input:checked+label { background:var(--ink); color:white; border-color:var(--ink) }
.panel { order:1; display:none; width:100%; padding-top:6px }
.switch>input:checked+label+.panel { display:block }
.split { display:grid; grid-template-columns:minmax(0,2.1fr) minmax(0,1fr); gap:16px; margin-top:18px }
.pad { padding:20px 22px }
.chart { width:100%; display:block; margin:12px 0; font:12px var(--mono); fill:var(--muted) }
.legend { display:flex; flex-wrap:wrap; gap:6px 20px; font-size:13px }
.dot { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:8px }
dl { margin:0 }
dt { color:var(--muted); font-size:13px; margin-top:16px }
dd { margin:3px 0 0; font-weight:600 }
summary { cursor:pointer; font-weight:600; padding:14px 18px }
summary span { color:var(--muted); font-weight:400; font-size:13px; margin-left:12px }
details { margin:10px 0 }
details[open] summary { border-bottom:1px solid var(--line) }
pre { white-space:pre-wrap; overflow-wrap:anywhere; margin:6px 0 0; font-size:13px;
   background:#f3f6f3; padding:12px; border-radius:4px }
.scripts { display:grid; grid-template-columns:1fr 1fr; gap:15px; margin:16px 0 }
.scripts>* { min-width:0 }
footer { padding:22px 0 40px; border-top:1px solid var(--line); font-size:13px; color:var(--muted) }
@media(max-width:760px) {
 .split,.scripts { grid-template-columns:1fr }
 .panel .scroll table,.panel tbody { display:block }
 .panel thead { position:absolute; clip:rect(0 0 0 0) }
 .panel tr { display:grid; grid-template-columns:26px minmax(0,1fr) minmax(0,1fr);
   border-bottom:1px solid var(--line); padding:12px 10px; row-gap:8px; align-items:center }
 .panel td { padding:0; border:0; min-width:0; max-width:none; font-size:13px }
 .panel td.rank { text-align:left }
 .panel td:nth-child(2) { min-width:0; padding-right:6px }
 .panel td:nth-child(3) { text-align:right }
 .panel td:nth-child(4) { grid-column:2; text-align:left }
 .panel td.num::before { content:attr(data-label); display:block; font:12px system-ui; color:var(--muted) }
 .panel td.elo { grid-column:2/-1; text-align:left; font-size:18px }
 .panel td.elo i { float:right; margin-top:5px }
 .panel td.elo::before { display:inline; margin-right:8px }
 .panel td.objective { grid-column:2/-1; text-align:left }
 .pad { padding:16px }
 .switch h2 { width:100% }
 aside { margin:0; max-width:100% }
 th,td { padding:11px 10px }
 .intro { padding-top:28px }
}
@media print {
 .switch>label,.switch>input { display:none }
 .switch>.panel { display:block }
 .box { break-inside:avoid }
 .scroll { overflow:visible }
 body { background:white }
 td,th { padding:6px; font-size:10px; min-width:auto }
 header { color:black }
}
"""


def _e(value):
    return escape(str(value)) if value is not None else _MISSING


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _fmt(x, spec=",.0f"):
    return format(x, spec) if _number(x) else _MISSING


def _time(ns):
    if not _number(ns):
        return _MISSING
    for factor, unit in ((1e9, "s"), (1e6, "ms"), (1e3, "μs")):
        if ns >= factor:
            return f"{ns / factor:.3g} {unit}"
    return f"{ns:.0f} ns"


def _memory(size):
    return f"{size / 2**20:.2f} MiB" if _number(size) else _MISSING


def _interval(bounds, spec=",.0f"):
    if isinstance(bounds, (tuple, list)) and len(bounds) == 2 and all(map(_number, bounds)):
        return f"<i>95% CI {_fmt(bounds[0], spec)}–{_fmt(bounds[1], spec)}</i>"
    return ""


def _table(headings, rows):
    header = "".join(f"<th scope='col'>{_e(x)}</th>" for x in headings)
    return (f"<div class='box scroll'><table><thead><tr>{header}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>")


def _scaling(samples, ids):
    """Plot medians of case medians, one series per leading entry."""
    grouped = defaultdict(lambda: defaultdict(list))
    for row in samples:
        size = row.get("bucket")
        time = row.get("wall_ns")
        if size is not None and _number(time) and time > 0 and row.get("solution") in ids:
            grouped[row["solution"], str(size)][row.get("case_id")].append(time)
    if not grouped:
        return "<p>Per-size timings unavailable.</p>"
    timings = {key: median(median(v) for v in cases.values()) for key, cases in grouped.items()}
    labels = sorted({key[1] for key in timings}, key=lambda s: (not s.isdecimal(), int(s) if s.isdecimal() else s))
    lo, hi = map(math.log10, (min(timings.values()), max(timings.values())))
    if hi - lo < .2:
        middle = (lo + hi) / 2
        lo, hi = middle - .1, middle + .1

    def x(index):
        return 357 if len(labels) == 1 else 90 + 534 * index / (len(labels) - 1)

    parts = ["<svg class='chart' viewBox='0 0 670 210' role='img' aria-label='"
             "Median time by input size on a logarithmic time axis'>"]
    for tick in range(5):
        y = 16 + 40 * tick
        label = _time(10 ** (hi - (hi - lo) * tick / 4))
        parts.append(f"<path d='M82 {y}H640' stroke='#d9e0d9'/>"
                     f"<text x='73' y='{y+4}' text-anchor='end'>{label}</text>")
    for i, label in enumerate(labels):
        if i % math.ceil(len(labels) / 7) == 0:
            parts.append(f"<text x='{x(i):.1f}' y='200' text-anchor='middle'>{_e(label[:10])}</text>")
    legend = []
    for name, color in zip(ids, _PALETTE):
        legend.append(f"<span><b class='dot' style='background:{color}'></b>{_e(name)}</span>")
        path, points = [], []
        start = True
        for i, label in enumerate(labels):
            value = timings.get((name, label))
            if value is None:
                start = True
                continue
            y = 16 + (hi - math.log10(value)) * 160 / (hi - lo)
            path.append(f"{'M' if start else 'L'}{x(i):.2f},{y:.2f}")
            start = False
            points.append(f"<circle cx='{x(i):.2f}' cy='{y:.2f}' r='4.5' fill='{color}' stroke='white'>"
                          f"<title>{_e(name)} · {_e(label)} · {_time(value)}</title></circle>")
        parts.append(f"<path d='{''.join(path)}' fill='none' stroke='{color}' stroke-width='2.3'/>")
        parts.extend(points)
    parts.append(f"</svg><div class='legend'>{''.join(legend)}</div>")
    return "".join(parts)


def _standings(name, pool, solutions, links, samples, policy):
    board = pool.get("leaderboard") or []
    excluded = pool.get("excluded") or {}
    body = []
    objective = pool.get("objective")
    extra = objective if objective not in ("wall_ns", "peak_bytes") else None
    rank = 0
    for i, entry in enumerate(board, 1):
        sid = entry["solution"]
        sol = solutions.get(sid) or {}
        label = _e(sid)
        if sid in links:
            label = f"<a href='#{links[sid]}'>{label}</a>"
        stack = str(sol.get("stack") or "")
        short = stack if len(stack) <= 48 else stack[:47] + "…"
        if i == 1 or board[i-2].get("elo") != entry.get("elo"):
            rank = i
        measured = (f"<td class='num objective' data-label='{_e(extra)}'>{_fmt(entry.get(extra), ',.2f')}</td>"
                    if extra else "")
        body.append(f"""<tr><td class='rank'>{rank}</td><td><b>{label}</b><i>{_e(sol.get('model'))}</i></td>
          <td>{_e(sol.get('language'))}<i>{_e(short)}</i></td>
          <td class='num' data-label='Time'>{_time(entry.get('wall_ns'))}</td>
          <td class='num' data-label='Peak memory'>{_memory(entry.get('peak_bytes'))}</td>{measured}
          <td class='num elo' data-label='Elo'>{_fmt(entry.get('elo'))}{_interval(entry.get('elo_ci95'))}</td></tr>""")
    parts = []
    if policy:
        parts.append(f"<h3>Policy · {_e(name)} · minimize {_e(objective)}</h3>")
        for key, label in (("mode_weights", "Modes"), ("bucket_weights", "Bucket weights"), ("limits", "Limits")):
            if pool.get(key):
                pairs = " · ".join(f"{_e(k)} {_fmt(v, '.4g')}" for k, v in pool[key].items())
                parts.append(f"<p class='fine'>{label} &nbsp;{pairs}</p>")
    if body:
        headers = ["#", "Solution / model", "Language / stack", "Time", "Peak memory"]
        if extra:
            headers.append("Package μJ" if extra == "energy_uj" else extra.capitalize())
        parts.append(_table(headers + ["Elo"], body))
        if len(body) == 1:
            parts.append("<p class='fine error'>No opponents. Elo stays at 1500.</p>")
        parts.append("<p class='fine'>Time and memory average case medians by size. "
                     "Elo intervals reflect variation across cases.</p>")
    else:
        parts.append("<p>No eligible solutions.</p>")
    for sid, reasons in excluded.items():
        reason = ", ".join(map(str, reasons)) if isinstance(reasons, list) else reasons
        parts.append(f"<p class='fine error'>{_e(sid)} excluded · {_e(reason)}</p>")
    if body and not policy:
        ids = [item["solution"] for item in board[:len(_PALETTE)]]
        chart = _scaling(samples, ids)
        fronts = pool.get("pareto") or {}

        def frontier(key):
            return ", ".join(map(_e, fronts[key])) if fronts.get(key) else "Unavailable"

        series = f" First {len(ids)} solutions shown." if len(ids) < len(board) else ""
        parts.append(f"""<div class='split'><div class='box pad'><h3>Time by input size · {_e(name)}</h3>
         <p class='fine'>Median of case medians. Log time scale. Sizes are evenly spaced.{series}</p>
         {chart}</div><div class='box pad'><h3>Pareto frontiers</h3>
         <p class='fine'>No rival improves one measure without worsening the other.</p>
         <dl><dt>Time × peak memory</dt><dd>{frontier('time_memory')}</dd>
         <dt>Time × package energy</dt><dd>{frontier('time_energy')}</dd></dl>
         <p class='fine'>Both measures must be available for every solution.</p></div></div>""")
    return "".join(parts)


def _comparisons(comparisons):
    rows = []
    factors = []
    resources = [
        ("peak_bytes", "Δ peak MiB", 2**20), ("cycles", "Δ cycles", 1),
        ("instructions", "Δ instructions", 1), ("energy_uj", "Δ package μJ", 1),
    ]
    available = {key for pair in comparisons for stats in (pair.get("modes") or {}).values()
                 for key, measurement in (stats.get("resource_deltas") or {}).items() if measurement}
    resources = [metric for metric in resources if metric[0] in available]
    for comparison in comparisons:
        note = comparison.get("evidence")
        evidence = f"<i>{_e(note)}</i>" if note else ""
        for mode, stats in (comparison.get("modes") or {}).items():
            accounting = stats.get("cpu_accounting")
            if accounting:
                values = "".join(f"<td class='num'>{_fmt(accounting.get(key), '.3g')}×</td>"
                                 for key in ("fewer_instructions_factor", "ipc_factor",
                                             "cycles_per_elapsed_ns_factor", "total_time_speedup"))
                factors.append(f"<tr><td>{_e(comparison.get('base'))} → {_e(comparison.get('candidate'))}"
                               f"</td><td>{_e(mode)}</td>{values}</tr>")
            speedup = stats.get("speedup")
            value = f"{speedup:.2f}×" if _number(speedup) else _MISSING
            cells = []
            for key, _, divisor in resources:
                metric = (stats.get("resource_deltas") or {}).get(key) or {}
                delta = metric.get("delta")
                change = _fmt(delta / divisor, "+,.3g") if _number(delta) else _MISSING
                cells.append(f"<td class='num'>{change}</td>")
            rows.append(f"""<tr><td>{_e(comparison.get('base'))} → <b>{_e(comparison.get('candidate'))}</b>{evidence}</td>
              <td>{_e(mode)}</td><td class='num'>{_time(stats.get('base_wall_ns'))}</td>
              <td class='num'>{_time(stats.get('candidate_wall_ns'))}</td>
              <td class='num'><b>{value}</b>{_interval(stats.get('speedup_ci95'), '.2f')}</td>{''.join(cells)}</tr>""")
    if not rows:
        return ""
    table = _table(["Parent → candidate", "Mode", "Before", "After", "Speedup",
                    *(label for _, label, _ in resources)], rows)
    if factors:
        table += "<h3>CPU accounting</h3>" + _table(
            ["Parent → candidate", "Mode", "Instruction reduction", "IPC", "Cycles / wall time",
             "Total speedup"], factors)
        table += ("<p class='fine'>The factors multiply to total speedup. "
                  "They use raw totals. The table above uses case medians. "
                  "These ratios cannot establish cause.</p>")
    return (f"<section class='block'><div class='row'><h2>Paired comparisons</h2></div>{table}"
            "<p class='fine'>Above 1× favors the candidate. Results cover all edits "
            "on matched inputs.</p></section>")


def _forecast(stats):
    if not stats or stats.get("status") != "ok":
        return ""
    rows = []
    for mode, outcome in (stats.get("modes") or {}).items():
        scores = outcome.get("brier") or {}
        cells = "".join(f"<td class='num'>{_fmt(scores.get(name), '.4f')}</td>"
                        for name in ("elo", "mean_latency", "chance"))
        rows.append(f"""<tr><td>{_e(mode)}</td><td class='num'>{_fmt(outcome.get('outcomes'))}</td>
                    <td class='num'>{_fmt(outcome.get('ties'))}</td>{cells}</tr>""")
    table = _table(["Mode", "Outcomes", "Ties", "Elo", "Mean latency", "Chance"], rows)
    return (f"<section class='block'><div class='row'><h2>Held-out prediction</h2>"
            f"<p>{_fmt(stats.get('train_cases'))} training cases · {_fmt(stats.get('test_cases'))} test cases</p>"
            f"</div>{table}<p class='fine'>Lower Brier scores indicate better predictions. "
            "Mean latency favors the faster solution. Chance predicts 0.5. "
            "Ties earn 0.5.</p></section>")


_COUNTERS = (
    ("cycles", "Cycles", ",.0f"), ("instructions", "Instructions", ",.0f"),
    ("ipc", "IPC", ".2f"), ("branch_misses", "Branch misses", ",.0f"),
    ("cache_misses", "Cache misses", ",.0f"), ("energy_uj", "Package μJ", ",.1f"),
    ("power_w", "Package W", ".2f"), ("gflops", "GFLOP/s", ".3g"),
    ("dram_gbps", "DRAM GB/s", ".3g"), ("arithmetic_intensity", "FLOP/B", ".3g"),
)


def _implementation(sid, sol, anchor, samples):
    rows = []
    measured = False
    for mode, records in samples.items():
        own = [r for r in records if r.get("solution") == sid]
        if not own:
            continue
        cells = []
        for key, _, fmt in _COUNTERS:
            values = [r.get(key) for r in own]
            complete = all(map(_number, values))
            measured |= complete
            value = _fmt(median(values), fmt) if complete else _MISSING
            cells.append(f"<td class='num'>{value}</td>")
        rows.append(f"<tr><td>{_e(mode)}</td>{''.join(cells)}</tr>")
    table = _table(["Mode", *(title for _, title, _ in _COUNTERS)], rows) if rows else ""
    if rows and not measured:
        table = "<p class='fine'>Hardware counters unavailable or incomplete.</p>"
    alias = f"<p>Shares results with {_e(sol['alias_of'])}.</p>" if sol.get("alias_of") else ""
    build_ms = sol.get("build_ms")
    build_time = _time(build_ms * 1e6) if _number(build_ms) else _MISSING
    return f"""<details class='box'><summary>{_e(sid)}
      <span>{_e(sol.get('language'))} · {_e(sol.get('status'))} · build {build_time}</span></summary>
      <div class='pad' id='{anchor}'><h3>{_e(sol.get('stack'))}</h3>
      <p>{_e(sol.get('description') or '')}</p>{alias}
      <div class='scripts'><div><small>Build script</small><pre>{_e(sol.get('build_script') or '—')}</pre></div>
      <div><small>Run script</small><pre>{_e(sol.get('run_script') or '—')}</pre></div></div>
      {table}<p class='fine'>Digest <code>{_e(sol.get('digest'))}</code></p></div></details>"""


def _methods(result):
    worker = result.get("worker") or {}
    method = (result.get("analysis") or {}).get("method") or {}
    outcomes = result.get("model_outcomes") or {}
    counts = ""
    if outcomes and result.get("track") != "demo":
        rows = [f"<tr><td>{_e(model)}</td><td>{_fmt(stats.get('passed'))}</td>"
                f"<td>{_fmt(stats.get('trials'))}</td></tr>"
                for model, stats in outcomes.items()]
        counts = ("<h3>Trial outcomes</h3>" + _table(["Model", "Passed", "Attempts scored"], rows)
                  + "<p class='fine'>Duplicates count toward solve rates. "
                    "Each configuration gets one rating.</p>")
    items = (("Runtime", worker.get("runtime")), ("Image", worker.get("image")),
             ("Peak memory scope", worker.get("peak_scope")),
             ("Workload digest", result.get("corpus_sha256")),
             ("Rating model", method.get("rating")), ("Tie rule", method.get("ties")),
             ("Uncertainty", method.get("uncertainty")), ("Bootstrap draws", method.get("bootstrap_reps")))
    details = "".join(f"<dt>{label}</dt><dd>{_e(value)}</dd>" for label, value in items if value is not None)
    if not details and not counts:
        return ""
    return (f"<details class='box'><summary>Experiment and rating method</summary>"
            f"<div class='pad'>{counts}<dl>{details}</dl></div></details>")


def render(result: dict) -> str:
    """Create a single-file, script-free document. No file or network access."""
    solutions = result.get("solutions") or {}
    config, host = result.get("config") or {}, result.get("host") or {}
    analysis = result.get("analysis") or {}
    modes = analysis.get("modes") or {}
    title = _e(str(result.get("problem") or "Benchmark").replace("-", " ").title())
    links = {sid: f"implementation-{i}" for i, sid in enumerate(solutions)}
    samples = defaultdict(list)
    for row in result.get("rows") or []:
        samples[row.get("mode")].append(row)
    failed = []
    for sid, sol in solutions.items():
        actual = solutions.get(sol.get("alias_of"), sol)
        if actual.get("status") != "passed":
            failed.append(f"{_e(sid)} ({_e(actual.get('status'))})")
    warning = (f"<p class='error notice'><b>Unranked runs</b> · {' · '.join(failed)}</p>" if failed else "")
    duplicates = [f"{_e(sid)} → {_e(sol.get('alias_of'))}" for sid, sol in solutions.items()
                  if sol.get("status") == "duplicate"]
    if duplicates:
        warning += f"<p class='block'>Identical configurations share one result · {' · '.join(duplicates)}</p>"
    tabs = []
    for policy, pools in ((False, modes), (True, analysis.get("policies") or {})):
        for name, pool in pools.items():
            idx = len(tabs)
            label = _e(name if policy else name.capitalize())
            checked = " checked" if not idx else ""
            content = _standings(name, pool or {}, solutions, links, samples.get(name, []), policy)
            tabs.append(f"""<input type='radio' name='mode' id='mode-{idx}'{checked}>
                <label for='mode-{idx}'>{label}</label><div class='panel'>{content}</div>""")
    controls = "".join(tabs) or "<p>No ratings available.</p>"
    details = "".join(_implementation(sid, sol, links[sid], samples) for sid, sol in solutions.items())
    sizes = ", ".join(map(_e, config.get("sizes") or [])) or _MISSING
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title} · Azad</title><style>{_CSS}</style></head>
<body><header><div>
<svg width="34" height="30" viewBox="0 0 34 30" aria-hidden="true">
<path fill="#a5f3d5" d="M0 28 14 2h7L7 28zm11 0 11-20 4 7-7 13zm11 0 6-10 6 10z"/></svg>
<strong>Azad</strong><small>Benchmark report</small><aside>{_e(result.get('run_id'))}</aside>
</div></header><main>
<section class="intro"><small>{_e(result.get("track"))} · Problem v{_e(result.get("problem_version"))}</small>
<div class="row"><h1>{title}</h1><b class="accent">{len(solutions)-len(failed)} / {len(solutions)} passed</b></div>
<div class="run"><b>{_e(host.get("cpu"))}</b><span>Sizes <b>{sizes}</b></span>
<span>Cases per size <b>{_e(config.get("samples"))}</b></span>
<span>Repeats <b>{_e(config.get("repeats"))}</b></span>
<span>Warm-ups <b>{_e(config.get("warmups"))}</b></span><span>Seed <b>{_e(config.get("seed"))}</b></span></div></section>
{warning}<section class="switch block"><h2>Standings</h2>{controls}</section>
{_comparisons(result.get("comparisons") or [])}
{_forecast(result.get("forecast"))}
<section class="block"><h2>Execution details</h2>
<p class="fine">Counters show medians across requests. A dash marks incomplete data.
Power and energy cover CPU packages. DRAM traffic spans memory controllers.</p>
{details}{_methods(result)}</section><footer>Azad · Ratings apply only to this workload, machine and set of opponents.</footer>
</main></body></html>"""
