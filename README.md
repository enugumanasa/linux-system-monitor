# Linux System Monitor

**Author:** Enugu Manasa  
**Location:** Bangalore, India

A lightweight monitoring toolkit for Linux written in **Bash and Python**. It samples CPU, memory, disk and load average, logs everything to CSV, raises **threshold alerts** (naming the process responsible), runs automatically through **cron**, and shows the results on a **web dashboard**.

![Dashboard](docs/dashboard.png)

*The screenshot is from a real run: a CPU burn was started a few seconds in, the monitor caught it, and logged one alert naming the busiest process.*

## What's inside

| File | Purpose |
|------|---------|
| `monitor.py` | Core monitor: collect metrics, check thresholds, write logs and alerts, summarise history |
| `dashboard.py` | Web dashboard with live charts (standard library only, no JavaScript libraries) |
| `sysinfo.sh` | Bash version: instant health snapshot using only `/proc`, `df`, `ps` |
| `setup_cron.sh` | Installs, removes or checks the cron job without touching your other cron entries |
| `simulate_load.py` | Burns CPU on purpose so you can watch an alert fire |
| `config.json` | Thresholds, log location, alert cooldown |
| `tests/` | 23 automated tests |

## Setup

```bash
# Ubuntu / Debian (or WSL on Windows)
sudo apt install python3 python3-pip
pip install -r requirements.txt        # just psutil (+ pytest for tests)
```

## Quick start

```bash
bash sysinfo.sh                       # instant snapshot, pure Bash
python3 monitor.py once            # one sample, logged to logs/metrics.csv
python3 monitor.py watch --interval 5
python3 monitor.py report          # averages / min / max from the log
python3 dashboard.py --serve       # open http://127.0.0.1:8000
```

### Try an alert

```bash
# terminal 1
python3 monitor.py watch --interval 3
# terminal 2
python3 simulate_load.py --seconds 15
```

Terminal 1 prints `ALERT: CPU usage is 100.0% (limit 85%) - busiest: python3(1234) ...` and the same line is appended to `logs/alerts.log`.

### Run it automatically with cron

```bash
bash setup_cron.sh install --dry-run   # preview the cron line
bash setup_cron.sh install             # every 5 minutes (INTERVAL=1 for every minute)
bash setup_cron.sh status
bash setup_cron.sh remove
```

If your system has no `crontab`, install it with `sudo apt install cron`. (On WSL you may also need `sudo service cron start`.)

## Commands

```
monitor.py [--config FILE] [--log-dir DIR] [--threshold NAME=VALUE ...] <command>

  once      take one sample           (--json, --no-log)
  watch     sample repeatedly         (--interval SECONDS, --count N, --no-log)
  report    summarise the CSV log     (--last N, --format table|json)
```

`once` exits with **0** when healthy and **2** when a threshold is exceeded, so it works inside scripts:

```bash
python3 monitor.py once --no-log || echo "server needs attention"
python3 monitor.py --threshold memory_percent=50 once     # temporary stricter limit
```

`sysinfo.sh` behaves the same way and takes limits from environment variables:

```bash
CPU_LIMIT=50 MEM_LIMIT=70 DISK_LIMIT=80 DISK_PATH=/home bash sysinfo.sh
```

## Configuration (`config.json`)

| Key | Default | Meaning |
|-----|---------|---------|
| `thresholds.cpu_percent` | 85 | alert when total CPU use is above this |
| `thresholds.memory_percent` | 85 | alert when memory in use is above this |
| `thresholds.disk_percent` | 90 | alert when the disk is fuller than this |
| `thresholds.load_per_cpu` | 1.5 | alert when 1-minute load divided by core count is above this |
| `disk_path` | `/` | which filesystem to watch |
| `log_dir` | `logs` | where `metrics.csv`, `alerts.log` and `cron.log` go |
| `alert_cooldown_seconds` | 300 | don't repeat the same alert more often than this |
| `top_processes` | 3 | how many busy processes to record |
| `max_log_mb` | 5 | rotate `metrics.csv` to `metrics.csv.1` beyond this size |

## Output files (in `logs/`)

- `metrics.csv` - one row per sample: timestamp, CPU %, memory %, memory MB, disk %, load 1/5/15, load per core, process count, busiest process
- `alerts.log` - one line per alert, e.g. `2026-12-19T17:42:02 ALERT cpu_percent CPU usage is 100.0% (limit 85%) - busiest: python3(769) ...`
- `cron.log` - output of scheduled runs

## How it works

- **Metrics** come from [psutil](https://psutil.readthedocs.io/), which reads `/proc` on Linux. `sysinfo.sh` reads `/proc` directly: CPU use is calculated from two `/proc/stat` readings one second apart, memory from `MemTotal` and `MemAvailable` in `/proc/meminfo`.
- **Per-process CPU** is a rate, so the monitor first primes every process, waits for the sampling window, then reads the values. The busiest process is attached to CPU and load alerts so you know where to look.
- **Memory "in use"** is `(total - available) / total`, because Linux uses spare RAM for disk cache and "free" memory alone would look alarming.
- **Load per core** divides the 1-minute load average by the number of cores. A load of 4 is fine on 8 cores and an overload on 2.
- **Alert cooldown** keeps a state file (`logs/.alert_state.json`) with the last alert time per metric. Without it, a cron job running every 5 minutes would log the same incident over and over.
- **Cron safety**: `setup_cron.sh` tags its line with `# linux-system-monitor` and only ever adds or removes that line.
- **Dashboard** is a single HTML page with inline SVG charts that adapts to dark mode and phone screens. With `--serve` it regenerates on every request and auto-refreshes every 10 seconds. It binds to `127.0.0.1` by default; use `--host 0.0.0.0` only on a network you trust, because the page shows process names.

## Tests

```bash
python3 -m pytest -q
```

Covers config merging and validation, threshold edge cases (a value equal to the limit is not a breach), per-metric cooldown, corrupt state and log files, CSV header and rotation, exit codes, and HTML escaping in the dashboard.

## Ideas to extend it

- Send alerts by email or a Slack/Telegram webhook.
- Monitor several disks or network throughput (`psutil.net_io_counters`).
- Run it as a `systemd` service instead of cron.

## License

Released under the [MIT License](LICENSE).
