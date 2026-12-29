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
    (folder / "old_hang.json").write_text(json.dumps(_hang(now - 8 * 86400, 1)))  # outside the last 7 days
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
    assert "no stack (the report does not say why)" in finding.detail


def test_a_window_closed_in_the_background_is_told_apart_from_a_real_freeze(tmp_path):
    """2026-12-28: both windows were behind another app. In one nothing showed a stuck page: Flowpad's own check was
    wrong. In the other the stack was caught: a real freeze, in use or not."""
    now = time.time()
    folder = tmp_path / "logs" / "main_desktop" / "renderer-failures"
    folder.mkdir(parents=True)
    behind = {"visibility": {"page": "hidden", "windowFocused": False}}
    wrong = _hang(now - 1200, 4847616) | behind | {"jsCallStack": {"error": "no answer within 3000 ms"}}
    real = _hang(now - 600, 56416) | behind | {"jsCallStack": "at render (app.js:1:2)"}
    # A computer that is stuck cannot list its programs: the sample from before the freeze says what filled the memory.
    sampled = {"families": {"chrome": {"memKB": 1877632}, "node": {"memKB": 2448496}}, "top": [{"name": "WhatsApp"}]}
    real |= {"rendererPid": 7, "processes": [{"pid": 7, "workingSetKB": 16384}]}
    real["machineProcesses"] = {"error": "no answer within 3000 ms", "lastSample": sampled}
    (folder / "1_hang.json").write_text(json.dumps(wrong))
    (folder / "2_hang.json").write_text(json.dumps(real))

    def sample(ago_s: float, seen: str, page: str) -> str:
        at = datetime.fromtimestamp(now - ago_s)
        return f"[{at:%Y-%m-%d %H:%M:%S}.690] [info]  [health] freeMB=1 visibility={seen} restarts10m=0 page={page}\n"

    (folder.parent / "27Dec2026_08_00_00.log").write_text(
        sample(8 * 86400, "hidden", "no-answer")  # outside the last 7 days
        + sample(900, "hidden", "no-answer")
        + sample(600, "hidden", '{"heapMB":89}')
        + sample(300, "visible", '{"heapMB":89}')
    )

    (finding,) = _diagnose().check_renderer_failures(SimpleNamespace(flow_home=tmp_path))

    said, *freezes = finding.detail.splitlines()
    assert "In 1 the person was not using the window and nothing shows that the page was stuck" in said
    assert "0 of 1 while visible; 1 of 2 while hidden" in said
    assert all("window not in use, page hidden" in line for line in freezes)
    assert (
        "most memory: node 2.3 GB, chrome 1.8 GB, page holds 16 MB in RAM" in freezes[1]
        and "WhatsApp" not in finding.detail
    )


def test_a_request_carries_the_freeze_of_yesterday_and_the_log_around_it(tmp_path):
    """The person restarts and asks a day later: the newest log is healthy, the proof is in yesterday's minute."""
    from flow_sdk.diagnose.app_freezes import failure_logs

    frozen = time.time() - 26 * 3600

    def line(after_s: float, text: str) -> str:
        return f"{datetime.fromtimestamp(frozen + after_s):%Y-%m-%d %H:%M:%S},000 INFO {text}\n"

    settings = SimpleNamespace(flow_home=tmp_path, logs_dir=tmp_path / "instance")
    failures, server = tmp_path / "logs" / "main_desktop" / "renderer-failures", settings.logs_dir / "server"
    failures.mkdir(parents=True)
    server.mkdir(parents=True)
    report = _hang(frozen, 900000, "visible") | {
        "title": "Flowpad: secret plan",
        "detail": {"silentMs": 20000},
        "jsCallStack": {"error": "no JavaScript ran within 3000 ms"},
        "machineProcesses": {"top": [{"name": "WhatsApp"}], "total": 400},
    }
    (failures / "a_hang.json").write_text(json.dumps(report))
    hours_of_noise = "".join(line(s, "quiet " + "x" * 60) for s in range(-20000, -200, 5))
    (server / "1Jan2026_08_00_00.log").write_text(
        hours_of_noise
        + line(-30, "terminal opened token=abcd1234efgh")
        + "Traceback (most recent call last):\n  File x\nValueError: taken\n"
        + line(3600, "an hour later")
    )
    (server / "2Jan2026_08_00_00.log").write_text(line(26 * 3600 - 5, "healthy now"))

    said, around = failure_logs(settings)

    assert "no stack (no JavaScript ran within 3000 ms)" in said.lines[0]
    assert "secret plan" not in str(said.lines) and "WhatsApp" not in str(said.lines)
    assert around.lines[0].endswith("INFO terminal opened token=[redacted]")
    assert around.lines[1:] == ["Traceback (most recent call last):", "ValueError: taken"]


def test_a_freeze_says_what_its_report_holds(tmp_path):
    """A desktop that records the window's memory in and out of RAM, its terminals and the printing one: the finding
    says them, and a report without them still makes its line."""
    now = time.time()
    folder = tmp_path / "logs" / "main_desktop" / "renderer-failures"
    folder.mkdir(parents=True)
    new = _hang(now - 600, 4000000, "visible") | {
        "url": "/dock/shell/agentic_process-1",
        "rendererMemory": {"inRamKB": 60 * 1024, "outOfRamKB": 1600 * 1024},
        "flowpad": {"page": {"terminals": 57, "terminalBufferMB": 1200}},
        "terminalOutput": {"aaaaaaaa-1": 2048, "bbbbbbbb-2": 512000},
    }
    (folder / "new_hang.json").write_text(json.dumps(new))
    failed = {"rendererMemory": {"error": "no answer"}, "terminalOutput": None, "flowpad": {"page": None}}
    (folder / "old_hang.json").write_text(json.dumps(_hang(now - 660, 4000000) | failed))

    (finding,) = _diagnose().check_renderer_failures(SimpleNamespace(flow_home=tmp_path))

    said, old, line = finding.detail.splitlines()
    assert "page holds 60 MB in RAM, 1600 MB out of RAM" in line
    assert "57 terminals loaded (~1200 MB of buffers)" in line
    assert "terminal bbbbbbbb printed 500 KB in the minute before" in line
    assert "At 1 of them most of the window's memory was out of RAM" in said
    assert "out of RAM" not in old and "terminal" not in old


def test_an_exception_is_quoted_not_the_header_of_its_traceback():
    lines = ["Traceback (most recent call last):", '  File "a.py", line 1', "    x()", "ValueError: taken", "INFO ok"]
    assert _diagnose().errors_in([*lines, *lines, "2026 ERROR: boom"]) == ["ValueError: taken", "2026 ERROR: boom"]


def test_the_agents_proof_travels_without_secrets_or_what_was_open(tmp_path):
    from flow_sdk.cli.commands.diagnose_cmd import _read_evidence

    page = "http://localhost:9007/dock/project/p1/editor/html/vfs/Users/dana/secret-plan.html?stateKey=abc"
    (tmp_path / "1-froze.log").write_text(f"18:41:21 renderer hung url={page}\napi_key=abcd1234efgh\n")
    (tmp_path / "2-empty.log").write_text("")

    (proof,) = _read_evidence(tmp_path)

    assert proof.file == "1-froze.log"
    assert proof.lines[0] == "18:41:21 renderer hung url=http://localhost:9007/dock/project/editor"
    assert "abcd1234efgh" not in proof.lines[1]


def test_a_log_line_does_not_say_who_the_person_is():
    from flow_sdk.diagnose.baseline import hide_personal

    said = {
        "login dana.levi@example.co.il ok": "login [email] ok",
        "GET /api/user?mail=dana%40example.com": "GET /api/user?mail=[email]",
        'File "/Users/dana/work/a.py", line 3': 'File "/Users/[user]/work/a.py", line 3',
        r"C:\\Users\\dana\\a.py": r"C:\\Users\\[user]\\a.py",
        "/home/dana/.claude/projects/-Users-dana-work": "/home/[user]/.claude/projects/-Users-[user]-work",
        "flowpad@0.2.297 loaded /api/v1/users/list": "flowpad@0.2.297 loaded /api/v1/users/list",
    }
    assert {line: hide_personal(line) for line in said} == said
