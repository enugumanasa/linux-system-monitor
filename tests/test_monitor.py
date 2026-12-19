"""Tests for the system monitor. Run with:  python3 -m pytest -q"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dashboard
import monitor


@pytest.fixture
def cfg():
    config = monitor.load_config()
    config["cpu_sample_seconds"] = 0.1  # keep tests fast
    return config


def make_metrics(**overrides):
    base = {
        "timestamp": "2026-12-19T10:00:00",
        "cpu_percent": 10.0,
        "memory_percent": 40.0,
        "memory_used_mb": 1000,
        "disk_percent": 50.0,
        "load_1m": 0.5,
        "load_5m": 0.4,
        "load_15m": 0.3,
        "load_per_cpu": 0.25,
        "process_count": 100,
        "top_process": "python3(42) cpu=9.0% mem=1.0%",
        "top_processes": [],
    }
    base.update(overrides)
    return base


# ---- configuration -------------------------------------------------------
def test_default_config_loads():
    assert monitor.load_config()["thresholds"]["cpu_percent"] == 85


def test_missing_explicit_config_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        monitor.load_config(str(tmp_path / "nope.json"))


def test_config_file_overrides_defaults(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"thresholds": {"cpu_percent": 50}, "top_processes": 5}))
    cfg = monitor.load_config(str(path))
    assert cfg["thresholds"]["cpu_percent"] == 50
    assert cfg["thresholds"]["memory_percent"] == 85  # untouched default
    assert cfg["top_processes"] == 5


def test_cli_overrides_and_validation():
    cfg = monitor.load_config(overrides=monitor.parse_overrides(["cpu_percent=12.5"]))
    assert cfg["thresholds"]["cpu_percent"] == 12.5
    with pytest.raises(ValueError):
        monitor.load_config(overrides={"bogus": 1})
    with pytest.raises(ValueError):
        monitor.parse_overrides(["cpu_percent"])
    with pytest.raises(ValueError):
        monitor.parse_overrides(["cpu_percent=abc"])


# ---- collection ----------------------------------------------------------
def test_collect_metrics_has_sane_values(cfg):
    m = monitor.collect_metrics(cfg)
    for field in ("cpu_percent", "memory_percent", "disk_percent"):
        assert 0 <= m[field] <= 100
    assert m["memory_used_mb"] > 0
    assert m["process_count"] > 0
    assert m["load_per_cpu"] >= 0
    assert set(monitor.CSV_FIELDS) <= set(m)


# ---- thresholds & alerts -------------------------------------------------
def test_no_breach_when_healthy():
    assert monitor.check_thresholds(make_metrics(), monitor.DEFAULT_CONFIG["thresholds"]) == []


def test_breach_detected_and_names_busiest_process():
    breaches = monitor.check_thresholds(
        make_metrics(cpu_percent=97.0, disk_percent=95.0), monitor.DEFAULT_CONFIG["thresholds"]
    )
    assert {b["metric"] for b in breaches} == {"cpu_percent", "disk_percent"}
    cpu = next(b for b in breaches if b["metric"] == "cpu_percent")
    assert "python3(42)" in cpu["message"]


def test_value_equal_to_limit_is_not_a_breach():
    assert monitor.check_thresholds(make_metrics(cpu_percent=85.0), {"cpu_percent": 85.0}) == []


def test_cooldown_suppresses_repeat_alerts(tmp_path):
    state = tmp_path / "state.json"
    breach = [{"metric": "cpu_percent", "message": "x"}]
    assert len(monitor.apply_cooldown(breach, state, 300, now=1000)) == 1
    assert monitor.apply_cooldown(breach, state, 300, now=1100) == []  # within 5 min
    assert len(monitor.apply_cooldown(breach, state, 300, now=1400)) == 1  # after cooldown


def test_cooldown_is_per_metric(tmp_path):
    state = tmp_path / "state.json"
    monitor.apply_cooldown([{"metric": "cpu_percent"}], state, 300, now=1000)
    fresh = monitor.apply_cooldown([{"metric": "memory_percent"}], state, 300, now=1001)
    assert len(fresh) == 1


def test_corrupt_state_file_is_tolerated(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{not json")
    assert len(monitor.apply_cooldown([{"metric": "cpu_percent"}], state, 300)) == 1


# ---- logging & reporting -------------------------------------------------
def test_log_writes_header_once_and_appends(tmp_path):
    monitor.log_metrics(make_metrics(), tmp_path)
    monitor.log_metrics(make_metrics(cpu_percent=20.0), tmp_path)
    lines = (tmp_path / "metrics.csv").read_text().strip().splitlines()
    assert lines[0].startswith("timestamp,cpu_percent")
    assert len(lines) == 3
    assert "top_processes" not in lines[0]


def test_log_rotates_when_large(tmp_path):
    (tmp_path / "metrics.csv").write_text("x" * 2048)
    monitor.log_metrics(make_metrics(), tmp_path, max_mb=0.001)
    assert (tmp_path / "metrics.csv.1").exists()
    assert (tmp_path / "metrics.csv").read_text().startswith("timestamp")


def test_read_rows_roundtrip_and_skips_corrupt_lines(tmp_path):
    monitor.log_metrics(make_metrics(cpu_percent=33.0), tmp_path)
    with open(tmp_path / "metrics.csv", "a") as fh:
        fh.write("garbage,line\n")
    rows = monitor.read_rows(tmp_path / "metrics.csv")
    assert len(rows) == 1 and rows[0]["cpu_percent"] == 33.0


def test_summarize():
    rows = [make_metrics(cpu_percent=10.0), make_metrics(cpu_percent=30.0)]
    stats = monitor.summarize(rows)["cpu_percent"]
    assert stats == {"avg": 20.0, "min": 10.0, "max": 30.0}


# ---- command line --------------------------------------------------------
def test_once_returns_zero_when_healthy_and_two_on_breach(tmp_path, capsys):
    base = ["--log-dir", str(tmp_path)]
    ok = monitor.main(base + ["--threshold", "cpu_percent=101", "--threshold", "memory_percent=101",
                              "--threshold", "disk_percent=101", "--threshold", "load_per_cpu=1000", "once"])
    assert ok == 0
    bad = monitor.main(base + ["--threshold", "memory_percent=0", "once"])
    assert bad == 2
    assert "ALERT" in (tmp_path / "alerts.log").read_text()
    assert (tmp_path / "metrics.csv").exists()


def test_once_json_output(tmp_path, capsys):
    monitor.main(["--log-dir", str(tmp_path), "once", "--json", "--no-log"])
    data = json.loads(capsys.readouterr().out)
    assert "cpu_percent" in data and "top_processes" not in data
    assert not (tmp_path / "metrics.csv").exists()


def test_report_without_data_is_friendly(tmp_path, capsys):
    assert monitor.main(["--log-dir", str(tmp_path), "report"]) == 1
    assert "No data yet" in capsys.readouterr().out


def test_report_json_format(tmp_path, capsys):
    monitor.log_metrics(make_metrics(cpu_percent=10.0), tmp_path)
    monitor.log_metrics(make_metrics(cpu_percent=30.0), tmp_path)
    assert monitor.main(["--log-dir", str(tmp_path), "report", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["samples"] == 2
    assert data["metrics"]["cpu_percent"]["avg"] == 20.0
    assert data["alerts"] == 0


def test_bad_threshold_name_exits_cleanly(tmp_path):
    assert monitor.main(["--log-dir", str(tmp_path), "--threshold", "nope=1", "once"]) == 1


# ---- dashboard -----------------------------------------------------------
def test_dashboard_renders_charts_and_escapes_html(tmp_path):
    monitor.log_metrics(make_metrics(top_process="<script>alert(1)</script>"), tmp_path)
    monitor.log_metrics(make_metrics(cpu_percent=90.0), tmp_path)
    (tmp_path / "alerts.log").write_text("2026 ALERT cpu_percent <b>hot</b>\n")
    page = dashboard.render_dashboard(tmp_path, monitor.DEFAULT_CONFIG["thresholds"])
    assert page.count("<svg") == 4
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    assert "&lt;b&gt;hot" in page


def test_dashboard_with_no_data(tmp_path):
    page = dashboard.render_dashboard(tmp_path, monitor.DEFAULT_CONFIG["thresholds"])
    assert "No samples yet" in page


def test_single_point_chart_still_draws():
    svg = dashboard.svg_chart("CPU", [42.0], "#000", 100, "%")
    assert "<circle" in svg
