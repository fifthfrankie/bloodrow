"""Turns saved benchmark results into one web page. Used by bench.py."""
import html, math, statistics

# Marks differ in shape as well as colour, so the chart can be read without telling colours apart.
STYLES = [("m0", "circle"), ("m1", "square"), ("m2", "diamond"), ("m3", "ring")]
GROUPS = {"everyday": "Everyday questions", "read": "Finding rows", "write": "Writing", "mixed": "A busy app",
          "analytics": "Analysis", "startup": "Opening a database"}
CSS = """
:root{color-scheme:light dark;--bg:light-dark(#FFF3E8,#0A0405);--panel:light-dark(#fffaf5,#160B0D);--ink:light-dark(#0A0405,#FFF3E8);
--soft:light-dark(#6b5650,#b39f98);--line:light-dark(#e6d3c6,#3a2226);--m0:light-dark(#DC1F3A,#FF5A6E);--m1:light-dark(#2a78d6,#3987e5);--m2:light-dark(#eda100,#c98500)}
*{box-sizing:border-box}body{margin:0 auto;max-width:68rem;padding:1.5rem 1rem 4rem;background:var(--bg);color:var(--ink);font:15px/1.55 Inter,system-ui,sans-serif}
h1{font-size:1.9rem;line-height:1.2;margin:.2rem 0 .6rem;text-wrap:balance}h2{font-size:1.15rem;margin:2.2rem 0 .2rem}p{max-width:46rem;margin:.3rem 0}.soft{color:var(--soft)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.7rem;margin:1.3rem 0}.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:.8rem 1rem}
.tile b{display:block;font-size:1.75rem;line-height:1.2}.tile span{color:var(--soft);font-size:.85rem}
.key{position:sticky;top:0;background:var(--bg);display:flex;flex-wrap:wrap;gap:.3rem 1.2rem;padding:.6rem 0;border-bottom:1px solid var(--line);z-index:1}.key span{display:flex;align-items:center;gap:.4rem}
svg{display:block;width:100%;height:auto;overflow:visible}svg text{fill:var(--ink);font:13px Inter,system-ui,sans-serif}svg .tick{fill:var(--soft);font-size:11px}svg .grid{stroke:var(--line)}svg .link{stroke:var(--line);stroke-width:2}
.m0{fill:var(--m0)}.m1{fill:var(--m1)}.m2{fill:var(--m2)}.m3{fill:var(--bg);stroke:var(--m0);stroke-width:2}.dot{stroke:var(--bg);stroke-width:1.5}.m3.dot{stroke:var(--m0);stroke-width:2}
.row:hover .hit,.row:focus .hit{fill:var(--panel)}.row{outline:none}.hit{fill:transparent}
.scroll{overflow-x:auto}.scroll>svg{min-width:42rem}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:.88rem}td,th{padding:.3rem .6rem;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}td:first-child,th:first-child{text-align:left}.best{font-weight:700}
details{margin:.4rem 0 0}summary{cursor:pointer;color:var(--soft)}#tip{position:fixed;pointer-events:none;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:.5rem .7rem;font-size:.85rem;box-shadow:0 4px 18px #0003;white-space:pre;z-index:2}
"""
JS = """
const tip = document.getElementById("tip");
for (const row of document.querySelectorAll(".row")) {
  const show = (x, y) => { tip.textContent = row.dataset.tip; tip.hidden = false;
    tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - tip.offsetWidth - 8)) + "px"; tip.style.top = Math.max(8, Math.min(y + 14, innerHeight - tip.offsetHeight - 8)) + "px"; };
  row.addEventListener("pointermove", e => show(e.clientX, e.clientY));
  row.addEventListener("pointerleave", () => tip.hidden = true);
  row.addEventListener("focus", () => { const b = row.getBoundingClientRect(); show(b.left + 200, b.bottom - 14); });
  row.addEventListener("blur", () => tip.hidden = true);
}
"""


def took(s):
    return f"{s * 1e6:.0f} µs" if s < 1e-3 else f"{s * 1e3:.3g} ms" if s < 1 else f"{s:.2f} s"


def times(v):
    return f"{v:,.0f}" if v >= 10 else f"{v:.2g}"


def size(b):
    return f"{b / 1e6:,.0f} MB" if b >= 1e8 else f"{b / 1e6:.3g} MB"


def mark(style, x, y, cls="dot"):
    c, shape = STYLES[style]
    if shape == "square":
        return f"<rect class='{c} {cls}' x='{x - 5:.1f}' y='{y - 5}' width='10' height='10' rx='1.5'/>"
    if shape == "diamond":
        return f"<path class='{c} {cls}' d='M{x:.1f} {y - 7}l7 7l-7 7l-7 -7z'/>"
    return f"<circle class='{c} {cls}' cx='{x:.1f}' cy='{y}' r='{6 if style == 0 else 5}'/>"


def speedup(us, them, names):
    """How many times our speed is of theirs, over the workloads both finished."""
    xs = [them[n]["seconds"] / us[n]["seconds"] for n in names if "seconds" in us[n] and "seconds" in them.get(n, {})]
    return statistics.geometric_mean(xs) if xs else None


def chart(names, runs, style, lo, hi):
    left, right, step = 190, 960, 30
    x = lambda s: left + (math.log10(s) - lo) / (hi - lo) * (right - left)
    high = len(names) * step + 8
    out = [f"<svg viewBox='0 0 980 {high + 22}' role='group' aria-label='Time taken, shorter is better'>"]
    for d in range(lo, hi + 1):
        out.append(f"<line class='grid' x1='{x(10 ** d):.1f}' x2='{x(10 ** d):.1f}' y1='0' y2='{high}'/><text class='tick' text-anchor='middle' x='{x(10 ** d):.1f}' y='{high + 15}'>{took(10.0 ** d)}</text>")
    for k, name in enumerate(names):
        y = k * step + step // 2
        at = [(r["workloads"].get(name, {}).get("seconds"), r) for r in runs]
        done = [(s, r) for s, r in at if s]
        label = name.replace("_", " ")
        tip = label + "\n" + "\n".join(f"{r['name']}: {took(s) if s else r['workloads'].get(name, {}).get('error', 'not run')}" for s, r in at)
        out.append(f"<g class='row' tabindex='0' role='img' aria-label='{html.escape(tip, quote=True)}' data-tip='{html.escape(tip, quote=True)}'>"
                   f"<rect class='hit' x='0' y='{k * step}' width='980' height='{step}' rx='6'/><text x='8' y='{y + 4}'>{html.escape(label)}</text>")
        if done:
            out.append(f"<line class='link' x1='{x(min(s for s, _ in done)):.1f}' x2='{x(max(s for s, _ in done)):.1f}' y1='{y}' y2='{y}'/>")
        # Ours last, so it is never hidden.
        out += [mark(style[r["name"]], x(s), y) for s, r in reversed(done)]
        out.append("</g>")
    return "".join(out) + "</svg>"


def page(results):
    esc = html.escape
    scales = sorted({r["rows"]: r["scale"] for r in results}.items())
    rows, top = scales[-1]
    runs = [r for r in results if r["scale"] == top]
    ours, others = runs[0], runs[1:]
    # SQLite and DuckDB keep their marks; an earlier version of ours is a hollow ring.
    style = {ours["name"]: 0} | {r["name"]: {"SQLite": 1, "DuckDB": 2}.get(r["name"], 3) for r in others}
    names = [n for n, w in ours["workloads"].items()]
    spread = [w["seconds"] for r in runs for w in r["workloads"].values() if "seconds" in w]
    lo, hi = math.floor(math.log10(min(spread))), math.ceil(math.log10(max(spread)))
    small = {r["name"]: r["workloads"] for r in results if r["scale"] == scales[0][1]}

    tiles = []
    for r in others:
        v = speedup(ours["workloads"], r["workloads"], names)
        if v:
            both = [n for n in names if "seconds" in ours["workloads"][n] and "seconds" in r["workloads"].get(n, {})]
            wins = sum(ours["workloads"][n]["seconds"] < r["workloads"][n]["seconds"] for n in both)
            tiles.append(f"<div class=tile><b>{times(v)}x</b>the speed of {esc(r['name'])}<br><span>quicker on {wins} of {len(both)} tests</span></div>")
    against = lambda get: " · ".join(f"{esc(r['name'])} {size(get(r))}" for r in others if get(r))
    if ours["db_bytes"]:
        tiles.append(f"<div class=tile><b>{size(ours['db_bytes'])}</b>on disk<br><span>{against(lambda r: r['db_bytes'])}</span></div>")
    key = "".join(f"<span><svg viewBox='-9 -9 18 18' style='width:18px'>{mark(style[r['name']], 0, 0)}</svg>{esc(r['name'])}</span>" for r in runs)
    body = []
    for g, title in GROUPS.items():
        mine = [n for n in names if ours["workloads"][n]["group"] == g]
        if not mine:
            continue
        said = [f"{times(v)}x the speed of {esc(r['name'])}" for r in others if (v := speedup(ours["workloads"], r["workloads"], mine))]
        grown = len(scales) > 1
        head = "".join(f"<th>{esc(r['name'])}" for r in runs) + (f"<th>{esc(ours['name'])} with {rows // scales[0][0]}x the rows" if grown else "")
        lines = []
        for n in mine:
            ts = [r["workloads"].get(n, {}).get("seconds") for r in runs]
            best = min((t for t in ts if t), default=None)
            cells = "".join(f"<td class={'best' if t == best else 'n'}>{took(t) if t else '–'}" for t in ts)
            before = small.get(ours["name"], {}).get(n, {}).get("seconds")
            if grown:
                cells += f"<td>{times(ts[0] / before)}x longer" if ts[0] and before and ts[0] > before else "<td>no longer"
            lines.append(f"<tr><td>{esc(n.replace('_', ' '))}{cells}")
        body.append(f"<h2>{title}</h2><p class=soft>{esc(ours['name'])}: {', '.join(said) or 'no result'}.</p><div class=scroll>{chart(mine, runs, style, lo, hi)}</div>"
                    f"<details><summary>Numbers</summary><div class=scroll><table><tr><th>Test{head}{''.join(lines)}</table></div></details>")
    lost = [n.replace("_", " ") for n in names if any(r["workloads"].get(n, {}).get("error", "").startswith("left out") for r in runs)]
    notes = f"<p class=soft>DuckDB is left out of {' and '.join(lost)} on every machine: on macOS it does not make the drive write its cache, so its commits would look falsely quick.</p>" if lost else ""
    return f"""<!doctype html><html lang=en-GB><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{esc(ours['name'])} benchmarks</title>
<style>{CSS}</style><h1>{esc(ours['name'])} against {esc(', '.join(r['name'] for r in others) or 'the clock')}</h1>
<p>{len(names)} tests on {rows:,} orders. Every answer is checked against SQLite's, and each time is the median of {ours['rounds']} runs, with the engines taking turns to go first.</p>
<p class=soft>{esc(ours['machine'])}, {esc(ours['when'][:10])}. "Times the speed" is a geometric mean. Bloodrow holds the whole database in memory and does far less than the others, so this is not like for like.</p>
<div class=tiles>{''.join(tiles)}</div><div class=key>{key}<span class=soft>Further left is quicker. Each gridline is ten times the last.</span></div>
{''.join(body)}{notes}<div id=tip hidden></div><script>{JS}</script></html>"""
