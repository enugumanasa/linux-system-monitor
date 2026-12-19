# Linux System Monitor: file-by-file explanation

Read this after you have run the project once. Each section says what a file does, how it works, and what you can say about it in an interview.

## The big picture

```
 /proc and the kernel                monitor.py                        outputs
 (CPU, RAM, disk, load)  ->  collect -> check limits -> log   ->   logs/metrics.csv
                                              |                    logs/alerts.log
                                              +-> alert (with cooldown)
                                                                   dashboard.py -> web page
 cron runs "monitor.py once" every 5 minutes  <-  setup_cron.sh
```

The monitor takes a measurement, compares it with limits from `config.json`, saves it, and raises an alert if a limit is exceeded. Cron repeats this automatically. The dashboard reads the saved CSV and draws charts.

---

## `monitor.py` - the core

Main parts, in the order they run:

1. **`load_config`:** starts from built-in defaults, then applies `config.json`, then any `--threshold` options from the command line. Later sources win. Unknown threshold names raise a clear error.
2. **`sample_processes` and `collect_metrics`:**
   - CPU percentage is a *rate*: it only means something between two moments. So the code first reads every process once, waits (default 1 second), then reads again.
   - **Memory in use = (total - available) / total.** Linux keeps spare RAM as a file cache, so "free" memory alone always looks nearly empty. "Available" is the honest number.
   - **Load per core** = 1-minute load average divided by number of cores. A load of 4 is fine on 8 cores and an overload on 2.
   - The busiest process is recorded so alerts can name the culprit.
3. **`check_thresholds`:** returns a list of breaches. A value *equal* to the limit is not a breach (a test checks this).
4. **`apply_cooldown`:** remembers (in `logs/.alert_state.json`) when each metric last alerted. If cron runs every 5 minutes during a 1-hour spike, you get one alert, not twelve. It tolerates a corrupt state file by starting fresh.
5. **`log_metrics`:** appends one row to `metrics.csv` (writing the header only once) and rotates the file to `metrics.csv.1` when it passes 5 MB, so logs can't fill the disk.
6. **`read_rows` and `summarize`:** read the CSV back, skip any damaged line, and compute average, minimum and maximum per metric.
7. **Commands:** `once` (exit code 0 healthy, 2 if a limit is exceeded), `watch` (repeat until Ctrl+C), `report` (summary).

**Exit codes matter:** shell scripts check them. `python3 monitor.py once || echo "problem"` runs the echo only when the exit code is non-zero.

**My addition: `report --format json`.** The same summary, but printed as JSON so another program can read it. It reuses the same `summarize` function and only changes how the result is printed. A test checks the JSON contents.

## `dashboard.py` - the web page

- Builds one HTML page as a string, with **inline SVG** charts: no libraries, no internet needed.
- `svg_chart` converts each value to x/y coordinates: x spreads samples evenly across the width; y is scaled between 0 and the maximum, flipped because SVG's y-axis points down.
- **`html.escape`** is applied to anything that comes from the system (process names, alert text). Without it, a process called `<script>...` could run code in your browser. This is called cross-site scripting, and a test checks that it is handled.
- `--serve` uses Python's built-in `http.server`, regenerates the page on every request, and refreshes every 10 seconds. It listens on `127.0.0.1` (your own machine only) by default.

## `sysinfo.sh` - the Bash version

Does the same job as a quick snapshot using only Linux's own files:
- **CPU:** reads the first line of `/proc/stat` twice, one second apart, and computes `(total change - idle change) / total change`.
- **Memory:** reads `MemTotal` and `MemAvailable` from `/proc/meminfo`.
- **Disk:** parses `df -P` output with `awk`.
- `set -euo pipefail` makes the script stop on errors and unset variables instead of carrying on silently.
- Limits come from environment variables with defaults (`${CPU_LIMIT:-85}`). Exit code 2 means a limit was exceeded.

## `setup_cron.sh` - scheduling

- Cron line `*/5 * * * *` means "every 5 minutes". `>> logs/cron.log 2>&1` appends normal output *and* errors (`2>&1` joins stderr to stdout) to a log file.
- The script tags its line with `# linux-system-monitor` and only ever adds or removes that line, so your other cron jobs are never touched.
- It builds the full new crontab in a variable *before* installing it. An earlier version piped `crontab -l` straight into `crontab -`, which could wipe the file while it was still being read; testing caught that.
- `--dry-run` shows the line without installing it.

## `simulate_load.py`

Starts one busy-loop process per CPU core for a few seconds, so you can watch the monitor raise a real alert. It uses Python's `multiprocessing`.

## `config.json`

All limits and settings in one place, so you can change behaviour without touching code.

## `tests/test_monitor.py`

23 automated tests covering: config merging and bad input, threshold edge cases, per-metric cooldown, corrupt files, CSV header and rotation, exit codes, JSON report, and HTML escaping in the dashboard. Run with `python3 -m pytest -q`.

## Other files

| File | Purpose |
|------|---------|
| `requirements.txt` | Needs only `psutil` |
| `docs/dashboard.png` | Screenshot from a real run with a CPU spike |
| `.gitignore` | Skips `logs/`, caches and the generated dashboard |
| `LICENSE` | MIT license with your name |

---

## Likely interview questions

1. **What is load average?** The average number of processes running or waiting to run over 1, 5 and 15 minutes. It must be compared with the number of cores.
2. **Why `MemAvailable` and not `MemFree`?** Linux uses spare RAM as cache, and available memory counts what could be reclaimed.
3. **How does psutil get its data?** On Linux it reads the `/proc` files, the same ones `sysinfo.sh` reads directly.
4. **Why a cooldown on alerts?** To avoid alert spam from one long incident.
5. **What does `2>&1` do?** Sends error output to the same place as normal output.
6. **Cron versus a systemd service?** Cron starts a short job on a schedule; a systemd service keeps one long-running process alive and restarts it if it dies. Your `watch` command could run as a service.
7. **How do you stop XSS in the dashboard?** Escape every untrusted string before putting it in HTML.
8. **What did you add yourself?** `report --format json`: explain why machine-readable output is useful and how the test checks it.
