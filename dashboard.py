#!/usr/bin/env python3
"""Web dashboard for the system monitor (standard library only).

    python3 dashboard.py                    # write dashboard.html once
    python3 dashboard.py --serve            # live dashboard at http://127.0.0.1:8000
    python3 dashboard.py --serve --port 9000

The page is one self-contained HTML file with inline SVG charts - no
JavaScript libraries, no internet access needed.
"""

from __future__ import annotations

import argparse
import html
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from monitor import BASE_DIR, LABELS, load_config, read_rows, resolve_log_dir, summarize

CHARTS = [
    # field, title, colour, fixed y-max (None = auto), unit
    ("cpu_percent", "CPU usage", "#2563eb", 100, "%"),
    ("memory_percent", "Memory usage", "#16a34a", 100, "%"),
    ("disk_percent", "Disk usage", "#d97706", 100, "%"),
    ("load_per_cpu", "Load per CPU core", "#7c3aed", None, ""),
]

CSS = """
:root{--bg:#f7f8fa;--card:#fff;--text:#1f2937;--muted:#6b7280;--grid:#e5e7eb;--bad:#dc2626}
@media (prefers-color-scheme:dark){
:root{--bg:#0f1318;--card:#171c23;--text:#e5e7eb;--muted:#9ca3af;--grid:#2b323c;--bad:#f87171}}
*{box-sizing:border-box}
body{margin:0;padding:24px 16px;background:var(--bg);color:var(--text);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:980px;margin:0 auto}
h1{margin:0 0 4px;font-size:24px} h2{font-size:16px;margin:0 0 8px}
.sub{color:var(--muted);margin-bottom:20px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--grid);border-radius:10px;padding:14px 16px}
.card .label{color:var(--muted);font-size:13px}
.card .value{font-size:28px;font-weight:600}
.card .meta{color:var(--muted);font-size:12px}
.charts{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px;margin-bottom:16px}
svg{width:100%;height:auto;display:block}
svg text{fill:var(--muted);font-size:11px}
svg .grid{stroke:var(--grid);stroke-width:1}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--grid)}
th{color:var(--muted);font-weight:500}
.bad{color:var(--bad)} .empty{color:var(--muted);padding:12px 0}
@media (max-width:480px){.charts{grid-template-columns:1fr}}
"""


def svg_chart(title: str, values: list[float], color: str, ymax: float | None, unit: str) -> str:
    width, height = 640, 170
    left, right, top, bottom = 44, 12, 12, 22
    if not values:
        return '<div class="empty">No data yet.</div>'

    ymax = ymax or max(max(values) * 1.25, 0.5)
    plot_w, plot_h = width - left - right, height - top - bottom
    n = len(values)

    def x(i: int) -> float:
        return left + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)

    def y(v: float) -> float:
        return top + plot_h * (1 - min(v, ymax) / ymax)

    grid = ""
    for frac in (0, 0.5, 1):
        gy = top + plot_h * (1 - frac)
        label = f"{ymax * frac:.0f}" if ymax >= 10 else f"{ymax * frac:.2f}"
        grid += (
            f'<line class="grid" x1="{left}" x2="{width - right}" y1="{gy:.1f}" y2="{gy:.1f}"/>'
            f'<text x="{left - 6}" y="{gy + 4:.1f}" text-anchor="end">{label}{unit}</text>'
        )
    points = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values))
    area = f"{x(0):.1f},{top + plot_h} {points} {x(n - 1):.1f},{top + plot_h}"
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)} over time">'
        f"{grid}"
        f'<polygon points="{area}" fill="{color}" opacity="0.12"/>'
        f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle cx="{x(n - 1):.1f}" cy="{y(values[-1]):.1f}" r="3.5" fill="{color}"/>'
        f"</svg>"
    )


def read_alert_lines(log_dir: Path, limit: int = 10) -> list[str]:
    path = log_dir / "alerts.log"
    if not path.is_file():
        return []
    return path.read_text(encoding="utf-8").splitlines()[-limit:][::-1]


def render_dashboard(
    log_dir: Path, thresholds: dict, refresh: int | None = None, max_points: int = 200
) -> str:
    rows = read_rows(log_dir / "metrics.csv")[-max_points:]
    stats = summarize(rows)
    latest = rows[-1] if rows else None

    cards = ""
    for field, title, color, _ymax, unit in CHARTS:
        if latest:
            value = latest[field]
            limit = thresholds.get(field)
            cls = "bad" if limit is not None and value > limit else ""
            digits = 1 if unit else 2
            cards += (
                f'<div class="card"><div class="label">{html.escape(title)}</div>'
                f'<div class="value {cls}">{value:g}{unit}</div>'
                f'<div class="meta">avg {stats[field]["avg"]:.{digits}f}{unit} &middot; '
                f'max {stats[field]["max"]:.{digits}f}{unit} &middot; limit {limit:g}{unit}</div></div>'
            )
    if not cards:
        cards = '<div class="card empty">No samples yet - run <code>python3 monitor.py once</code>.</div>'

    charts = "".join(
        f'<div class="card"><h2>{html.escape(title)}</h2>'
        f'{svg_chart(title, [r[field] for r in rows], color, ymax, unit)}</div>'
        for field, title, color, ymax, unit in CHARTS
    )

    alerts = read_alert_lines(log_dir)
    alert_html = (
        "<table>" + "".join(f'<tr><td class="bad">{html.escape(a)}</td></tr>' for a in alerts) + "</table>"
        if alerts
        else '<div class="empty">No alerts logged. All good.</div>'
    )

    recent = "".join(
        f"<tr><td>{html.escape(r['timestamp'])}</td><td>{r['cpu_percent']:g}%</td>"
        f"<td>{r['memory_percent']:g}%</td><td>{r['disk_percent']:g}%</td>"
        f"<td>{r['load_1m']:g}</td><td>{html.escape(r['top_process'])}</td></tr>"
        for r in rows[-10:][::-1]
    )
    recent_html = (
        "<table><tr><th>Time</th><th>CPU</th><th>Memory</th><th>Disk</th><th>Load 1m</th>"
        f"<th>Busiest process</th></tr>{recent}</table>"
        if recent
        else '<div class="empty">No samples yet.</div>'
    )

    meta_refresh = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    span = f"{rows[0]['timestamp']} to {rows[-1]['timestamp']}" if rows else "no data"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{meta_refresh}<title>System Monitor</title><style>{CSS}</style></head>
<body><main>
<h1>System Monitor</h1>
<div class="sub">{len(rows)} samples ({html.escape(span)}) &middot; generated {datetime.now():%Y-%m-%d %H:%M:%S}</div>
<div class="cards">{cards}</div>
<div class="charts">{charts}</div>
<div class="card" style="margin-bottom:12px"><h2>Recent alerts</h2>{alert_html}</div>
<div class="card"><h2>Latest samples</h2>{recent_html}</div>
</main></body></html>"""


def serve(host: str, port: int, log_dir: Path, thresholds: dict, refresh: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (name required by http.server)
            if self.path.split("?")[0] not in ("/", "/index.html"):
                self.send_error(404)
                return
            body = render_dashboard(log_dir, thresholds, refresh).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # keep the terminal quiet
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Dashboard running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="System monitor dashboard.")
    parser.add_argument("--config")
    parser.add_argument("--log-dir")
    parser.add_argument("--output", default=str(BASE_DIR / "dashboard.html"))
    parser.add_argument("--serve", action="store_true", help="serve live over HTTP")
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other machines")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--refresh", type=int, default=10, help="auto-refresh seconds when serving")
    args = parser.parse_args()

    cfg = load_config(args.config)
    log_dir = resolve_log_dir(cfg, args.log_dir)
    if args.serve:
        serve(args.host, args.port, log_dir, cfg["thresholds"], args.refresh)
    else:
        Path(args.output).write_text(render_dashboard(log_dir, cfg["thresholds"]), encoding="utf-8")
        print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
