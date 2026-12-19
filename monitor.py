#!/usr/bin/env python3
"""Linux system monitor.

Author: Enugu Manasa

Collects CPU, memory, disk and load-average metrics, appends them to a CSV
log, and raises alerts (alerts.log + stderr) when a threshold is crossed.

Usage
-----
    python3 monitor.py once                       # one sample (cron-friendly)
    python3 monitor.py watch --interval 5         # keep sampling until Ctrl+C
    python3 monitor.py report --last 100          # summarise the CSV log
    python3 monitor.py report --format json       # same, as JSON
    python3 monitor.py once --threshold cpu_percent=10   # override a limit

Exit status of ``once``: 0 = healthy, 2 = at least one threshold exceeded.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_CONFIG = {
    "thresholds": {
        "cpu_percent": 85.0,
        "memory_percent": 85.0,
        "disk_percent": 90.0,
        "load_per_cpu": 1.5,
    },
    "disk_path": "/",
    "log_dir": "logs",
    "alert_cooldown_seconds": 300,
    "top_processes": 3,
    "cpu_sample_seconds": 1.0,
    "max_log_mb": 5,
}

CSV_FIELDS = [
    "timestamp",
    "cpu_percent",
    "memory_percent",
    "memory_used_mb",
    "disk_percent",
    "load_1m",
    "load_5m",
    "load_15m",
    "load_per_cpu",
    "process_count",
    "top_process",
]

NUMERIC_FIELDS = [f for f in CSV_FIELDS if f not in ("timestamp", "top_process")]

LABELS = {
    "cpu_percent": "CPU usage",
    "memory_percent": "Memory usage",
    "disk_percent": "Disk usage",
    "load_per_cpu": "Load per CPU core",
}
UNITS = {
    "cpu_percent": "%",
    "memory_percent": "%",
    "disk_percent": "%",
    "load_per_cpu": "",
}


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def load_config(path: str | None = None, overrides: dict | None = None) -> dict:
    """Merge defaults <- config file <- command-line threshold overrides."""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    config_path = Path(path) if path else BASE_DIR / "config.json"

    if config_path.is_file():
        with open(config_path, encoding="utf-8") as fh:
            user = json.load(fh)
        thresholds = user.pop("thresholds", {})
        cfg.update(user)
        cfg["thresholds"].update(thresholds)
    elif path:
        raise FileNotFoundError(f"Config file not found: {path}")

    for key, value in (overrides or {}).items():
        if key not in cfg["thresholds"]:
            valid = ", ".join(cfg["thresholds"])
            raise ValueError(f"Unknown threshold '{key}'. Valid names: {valid}")
        cfg["thresholds"][key] = float(value)
    return cfg


def parse_overrides(pairs: list[str] | None) -> dict:
    result = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise ValueError(f"--threshold expects name=value, got '{pair}'")
        key, value = pair.split("=", 1)
        try:
            result[key.strip()] = float(value)
        except ValueError:
            raise ValueError(f"Threshold '{key}' needs a number, got '{value}'") from None
    return result


def resolve_log_dir(cfg: dict, override: str | None = None) -> Path:
    directory = Path(override or cfg["log_dir"]).expanduser()
    if not directory.is_absolute():
        directory = BASE_DIR / directory
    directory.mkdir(parents=True, exist_ok=True)
    return directory


# --------------------------------------------------------------------------
# Metric collection
# --------------------------------------------------------------------------
def sample_processes(top_n: int, interval: float) -> tuple[float, list[dict]]:
    """Measure total CPU use and the busiest processes over ``interval`` seconds.

    psutil reports CPU percentage *between two calls*, so we prime every
    process first, wait, and then read the values.
    """
    procs = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            proc.cpu_percent(None)
            procs.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    total_cpu = psutil.cpu_percent(interval=interval)

    rows = []
    for proc in procs:
        try:
            rows.append(
                {
                    "pid": proc.pid,
                    "name": proc.name(),
                    "cpu_percent": proc.cpu_percent(None),
                    "memory_percent": proc.memory_percent(),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    rows.sort(key=lambda r: (r["cpu_percent"], r["memory_percent"]), reverse=True)
    return total_cpu, rows[: max(0, top_n)]


def format_process(proc: dict) -> str:
    return f"{proc['name']}({proc['pid']}) cpu={proc['cpu_percent']:.1f}% mem={proc['memory_percent']:.1f}%"


def collect_metrics(cfg: dict) -> dict:
    cpu, top = sample_processes(cfg["top_processes"], cfg["cpu_sample_seconds"])
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(cfg["disk_path"])
    try:
        load1, load5, load15 = os.getloadavg()
    except (AttributeError, OSError):  # not available on this platform
        load1 = load5 = load15 = 0.0
    cores = psutil.cpu_count() or 1

    return {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "cpu_percent": round(cpu, 1),
        "memory_percent": round(memory.percent, 1),
        "memory_used_mb": round((memory.total - memory.available) / 1024**2),
        "disk_percent": round(disk.percent, 1),
        "load_1m": round(load1, 2),
        "load_5m": round(load5, 2),
        "load_15m": round(load15, 2),
        "load_per_cpu": round(load1 / cores, 2),
        "process_count": len(psutil.pids()),
        "top_process": format_process(top[0]) if top else "",
        "top_processes": top,
    }


# --------------------------------------------------------------------------
# Thresholds, alerts and logging
# --------------------------------------------------------------------------
def check_thresholds(metrics: dict, thresholds: dict) -> list[dict]:
    """Return one breach dict for every metric above its limit."""
    breaches = []
    for metric, limit in thresholds.items():
        value = metrics.get(metric)
        if value is None or value <= limit:
            continue
        unit = UNITS.get(metric, "")
        message = f"{LABELS.get(metric, metric)} is {value}{unit} (limit {limit:g}{unit})"
        if metric in ("cpu_percent", "load_per_cpu") and metrics.get("top_process"):
            message += f" - busiest: {metrics['top_process']}"
        breaches.append({"metric": metric, "value": value, "limit": limit, "message": message})
    return breaches


def apply_cooldown(
    breaches: list[dict], state_path: Path, cooldown: float, now: float | None = None
) -> list[dict]:
    """Drop breaches that already alerted within the last ``cooldown`` seconds.

    Without this, a cron job running every 5 minutes would write the same
    alert over and over during one long incident.
    """
    now = time.time() if now is None else now
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}

    fresh = []
    for breach in breaches:
        if now - state.get(breach["metric"], 0) >= cooldown:
            fresh.append(breach)
            state[breach["metric"]] = now
    if fresh:
        state_path.write_text(json.dumps(state), encoding="utf-8")
    return fresh


def write_alerts(breaches: list[dict], timestamp: str, log_dir: Path) -> None:
    if not breaches:
        return
    with open(log_dir / "alerts.log", "a", encoding="utf-8") as fh:
        for breach in breaches:
            fh.write(f"{timestamp} ALERT {breach['metric']} {breach['message']}\n")
    for breach in breaches:
        print(f"ALERT: {breach['message']}", file=sys.stderr)


def log_metrics(metrics: dict, log_dir: Path, max_mb: float = 5) -> Path:
    """Append one row to ``metrics.csv`` (rotating it when it gets large)."""
    path = log_dir / "metrics.csv"
    if path.exists() and path.stat().st_size > max_mb * 1024 * 1024:
        path.replace(path.with_name(path.name + ".1"))
    is_new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        if is_new:
            writer.writeheader()
        writer.writerow(metrics)
    return path


def read_rows(path: Path) -> list[dict]:
    """Read ``metrics.csv`` back, converting numeric columns to floats."""
    if not Path(path).is_file():
        return []
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                for field in NUMERIC_FIELDS:
                    row[field] = float(row[field])
            except (KeyError, TypeError, ValueError):
                continue  # skip a truncated or corrupt line
            rows.append(row)
    return rows


def summarize(rows: list[dict]) -> dict:
    """Average / min / max for every numeric metric."""
    summary = {}
    for field in NUMERIC_FIELDS:
        values = [r[field] for r in rows]
        if values:
            summary[field] = {
                "avg": sum(values) / len(values),
                "min": min(values),
                "max": max(values),
            }
    return summary


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def format_status(m: dict) -> str:
    return (
        f"{m['timestamp']} | CPU {m['cpu_percent']:>5.1f}% | "
        f"MEM {m['memory_percent']:>5.1f}% ({m['memory_used_mb']} MB) | "
        f"DISK {m['disk_percent']:>5.1f}% | "
        f"load {m['load_1m']:.2f} {m['load_5m']:.2f} {m['load_15m']:.2f} | "
        f"procs {m['process_count']} | top: {m['top_process'] or '-'}"
    )


def run_once(cfg: dict, log_dir: Path, log: bool = True) -> tuple[dict, list[dict]]:
    metrics = collect_metrics(cfg)
    breaches = check_thresholds(metrics, cfg["thresholds"])
    if log:
        log_metrics(metrics, log_dir, cfg["max_log_mb"])
        fresh = apply_cooldown(
            breaches, log_dir / ".alert_state.json", cfg["alert_cooldown_seconds"]
        )
        write_alerts(fresh, metrics["timestamp"], log_dir)
    else:
        for breach in breaches:
            print(f"ALERT: {breach['message']}", file=sys.stderr)
    return metrics, breaches


def cmd_once(args, cfg, log_dir) -> int:
    metrics, breaches = run_once(cfg, log_dir, log=not args.no_log)
    if args.json:
        print(json.dumps({k: v for k, v in metrics.items() if k != "top_processes"}, indent=2))
    else:
        print(format_status(metrics))
    return 2 if breaches else 0


def cmd_watch(args, cfg, log_dir) -> int:
    count = 0
    try:
        while args.count is None or count < args.count:
            started = time.time()
            metrics, _ = run_once(cfg, log_dir, log=not args.no_log)
            print(format_status(metrics), flush=True)
            count += 1
            if args.count is not None and count >= args.count:
                break
            time.sleep(max(0.0, args.interval - (time.time() - started)))
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def cmd_report(args, cfg, log_dir) -> int:
    rows = read_rows(log_dir / "metrics.csv")
    if args.last:
        rows = rows[-args.last :]
    if not rows:
        print("No data yet. Run `python3 monitor.py once` or `watch` first.")
        return 1
    stats = summarize(rows)
    alerts_file = log_dir / "alerts.log"
    alert_count = sum(1 for _ in open(alerts_file, encoding="utf-8")) if alerts_file.exists() else 0

    if args.format == "json":  # machine-readable output for other tools
        print(
            json.dumps(
                {
                    "samples": len(rows),
                    "from": rows[0]["timestamp"],
                    "to": rows[-1]["timestamp"],
                    "metrics": stats,
                    "alerts": alert_count,
                },
                indent=2,
            )
        )
        return 0

    print(f"Samples: {len(rows)}   ({rows[0]['timestamp']}  ->  {rows[-1]['timestamp']})\n")
    print(f"{'Metric':<16}{'Average':>10}{'Min':>10}{'Max':>10}")
    print("-" * 46)
    for field, values in stats.items():
        print(f"{field:<16}{values['avg']:>10.2f}{values['min']:>10.2f}{values['max']:>10.2f}")
    print(f"\nAlerts logged: {alert_count}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Linux system monitor with threshold alerts.")
    parser.add_argument("--config", help="path to a JSON config file")
    parser.add_argument("--log-dir", help="directory for metrics.csv and alerts.log")
    parser.add_argument(
        "--threshold",
        action="append",
        metavar="NAME=VALUE",
        help="override a threshold, e.g. cpu_percent=50 (repeatable)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("once", help="take one sample")
    p.add_argument("--json", action="store_true", help="print metrics as JSON")
    p.add_argument("--no-log", action="store_true", help="print only, do not write logs")
    p.set_defaults(func=cmd_once)

    p = sub.add_parser("watch", help="sample repeatedly")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between samples")
    p.add_argument("--count", type=int, help="stop after N samples")
    p.add_argument("--no-log", action="store_true")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("report", help="summarise the log")
    p.add_argument("--last", type=int, help="only the most recent N samples")
    p.add_argument("--format", choices=["table", "json"], default="table", help="output style")
    p.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config, parse_overrides(args.threshold))
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    log_dir = resolve_log_dir(cfg, args.log_dir)
    return args.func(args, cfg, log_dir)


if __name__ == "__main__":
    sys.exit(main())
