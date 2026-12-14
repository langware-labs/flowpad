"""The shipped diagnose's memory check and window-freeze check (2026-12-01: a low-memory Windows machine
whose Flowpad window was restarted 9 times in 36 minutes, invisible to the server log)."""

import importlib.util
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import flow_sdk

GB = 1 << 30


def _diagnose():
    path = (
        Path(flow_sdk.__file__).parent / "system_projects/flowpad_assistant/agentic-assets/diagnose/flowpad/diagnose.py"
    )
    spec = importlib.util.spec_from_file_location("flowpad_diagnose", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def _hang(ts: float, free_kb: int, page=None) -> dict:
    r = {"kind": "hang", "at": _iso(ts), "systemMemory": {"total": 16392940, "free": free_kb}}
    if page:
        r["visibility"] = {"page": page}
    return r


def test_memory_verdict_thresholds():
    d = _diagnose()
    assert d.memory_verdict(int(0.6 * GB), 16 * GB) == "error"  # Shani's 0.6 GB free of 16
    assert d.memory_verdict(int(2.5 * GB), 36 * GB) == "error"  # under 10 %
    assert d.memory_verdict(8 * GB, 16 * GB, swap_percent=97) == "warning"
    assert d.memory_verdict(8 * GB, 16 * GB, swap_percent=20) is None
    # A 2 GB cloud box with three quarters of it free is not low (2026-12-10 help request).
    assert d.memory_verdict(int(1.4 * GB), int(1.9 * GB)) is None
    assert d.memory_verdict(int(0.15 * GB), int(1.9 * GB)) == "error"


def test_a_failed_call_shown_to_the_user_is_the_problem_and_a_quiet_one_is_a_fact():
    d = _diagnose()
    quiet = {"at": 1.0, "method": "GET", "path": "/api/v1/graph/compute_node/n/connection-token/X", "status": 404}
    shown = {"at": 2.0, "method": "POST", "path": "/api/v1/graph/compute_node/n/ops/status", "status": 403}
    (fact,) = d.failed_calls_finding([{**quiet, "shown": False}], "url")
    assert fact.severity == "info"
    (problem,) = d.failed_calls_finding([{**quiet, "shown": False}, {**shown, "shown": True}], "url")
    assert problem.severity == "warning"
    assert problem.title == "A cloud request failed: POST /api/v1/graph/compute_node/n/ops/status 403"
    assert d.failed_calls_finding([], "url") == []


def test_resources_check_reads_this_machine():
    (finding,) = _diagnose().check_resources(None)
    assert finding.id in {"A5.memory", "A5.memory_low"}
    assert "Available" in finding.detail and "Biggest processes" in finding.detail


def test_freeze_reports_make_one_finding_and_a_loop_is_an_error(tmp_path):
    folder = tmp_path / "logs" / "main_desktop" / "renderer-failures"
    folder.mkdir(parents=True)
    now = time.time()
    for i, (ago, free, page) in enumerate(
        [(30 * 60, 637280, "hidden"), (20 * 60, 2361696, None), (10 * 60, 900000, "visible")]
    ):
        (folder / f"{i}_hang.json").write_text(json.dumps(_hang(now - ago, free, page)))
    (folder / "old_hang.json").write_text(json.dumps(_hang(now - 3 * 86400, 1)))  # outside the last day
    (folder / "broken_hang.json").write_text("{not json")

    (finding,) = _diagnose().check_renderer_failures(SimpleNamespace(flow_home=tmp_path))

    assert finding.id == "G18.renderer_hangs"
    assert finding.severity == "error"  # 3 within one hour: a restart loop
    assert "3 time(s)" in finding.title
    assert "622 MB" in finding.detail  # lowest free memory, KB → MB
    assert "1 happened while the page was hidden" in finding.detail


def test_one_freeze_is_a_warning_and_none_is_silent(tmp_path):
    d = _diagnose()
    settings = SimpleNamespace(flow_home=tmp_path)
    assert d.check_renderer_failures(settings) == []
    folder = tmp_path / "logs" / "main_desktop" / "renderer-failures"
    folder.mkdir(parents=True)
    (folder / "a_hang.json").write_text(json.dumps(_hang(time.time() - 60, 4000000)))
    (finding,) = d.check_renderer_failures(settings)
    assert finding.severity == "warning"
