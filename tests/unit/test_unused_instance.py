"""A side instance that nobody needs any more ends itself, and only then.

2026-12-22: nine instances that sessions had launched held 15.8 GB; six of those sessions were over.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import psutil
import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, worker_identity
from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState
from flow_sdk.discovery.flowpad_discovery import DEFAULT_WEBHOOK_PATH
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.instances import registry, unused
from flow_sdk.instances.model import LauncherRecord, ProcRef
from flow_sdk.utils.environment import WORKER_ENV

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "instance_ctl.sh"
SESSION = str(uuid.uuid4())
AGENT = {WORKER_ENV: "1", worker_identity.MARKER_ENV: SESSION}
SLEEP = "import time; time.sleep(60)"


def _record(owner_session: str | None = SESSION, pid: int | None = None, frontend: int | None = None) -> LauncherRecord:
    name = get_instance_settings().instance_name
    rec = LauncherRecord(
        name=name, group=name, owner_session=owner_session,
        backend=ProcRef(pid=pid or os.getpid(), port=6071), frontend=ProcRef(pid=frontend, port=5071),
    )
    registry.write(rec)
    return rec


@pytest.fixture
def ended(monkeypatch, tmp_path) -> list:
    """This process is the backend of a side instance: unused for a day, its session over. Filled when it ends."""
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setattr(unused, "_last_used", time.monotonic() - 24 * 3600)
    monkeypatch.setattr(unused, "_has_child", lambda resting: False)
    monkeypatch.setattr(worker_identity, "running", lambda of: False)
    out: list = []
    monkeypatch.setattr(unused, "_end", out.append)
    _record()
    return out


@pytest.mark.asyncio
async def test_it_ends_when_nobody_needs_it(ended) -> None:
    await unused.end_if_unused()
    assert [rec.owner_session for rec in ended] == [SESSION]


def _used_meanwhile(of: str) -> bool:
    unused._last_used = time.monotonic()
    return False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "but",
    [
        pytest.param(lambda m: m.setattr(unused, "_connected", 1), id="a page is open"),
        pytest.param(lambda m: m.setattr(unused, "_last_used", time.monotonic() - 3600), id="used an hour ago"),
        pytest.param(lambda m: m.setattr(unused, "_has_child", lambda resting: True), id="a worker or agent runs"),
        pytest.param(lambda m: m.setattr(worker_identity, "running", lambda of: of == SESSION), id="its session runs"),
        pytest.param(lambda m: m.setattr(worker_identity, "running", _used_meanwhile), id="used at the last moment"),
        pytest.param(lambda m: _record(owner_session=""), id="launched by a person or with --keep"),
        pytest.param(lambda m: _record(owner_session=None), id="launched by an older script"),
        pytest.param(lambda m: _record(pid=1), id="this backend was started by hand"),
        pytest.param(lambda m: registry.delete(get_instance_settings().instance_name), id="no record, as for prod"),
    ],
)
async def test_it_stays(ended, monkeypatch, but) -> None:
    but(monkeypatch)
    await unused.end_if_unused()
    assert ended == []


@pytest.mark.asyncio
async def test_a_restart_of_flowpad_does_not_end_the_instance_of_an_open_session(ended, monkeypatch) -> None:
    for runs in (True, False):  # its worker is gone for a moment
        monkeypatch.setattr(worker_identity, "running", lambda of, runs=runs: runs)
        await unused.end_if_unused()
    assert ended == []


def test_a_child_counts_when_it_lasts_from_one_check_to_the_next(monkeypatch) -> None:
    scan, zombie, terminal = (
        Mock(pid=pid, **{"status.return_value": s})
        for pid, s in enumerate(("running", psutil.STATUS_ZOMBIE, "running"))
    )
    checks = iter([[scan, zombie], [zombie, terminal], [terminal], [terminal]])
    monkeypatch.setattr(unused, "_children", set())
    monkeypatch.setattr(unused.psutil, "Process", lambda: Mock(children=lambda: next(checks)))
    assert [unused._has_child(resting) for resting in (set(), set(), set(), {terminal.pid})] == [False, False, True, False]


@pytest.mark.asyncio
async def test_a_terminal_rests_while_nothing_runs_in_it(monkeypatch) -> None:
    """Six Claude sessions whose turns were over kept an instance of 1.5 GB up for days."""
    at_prompt = {"idle shell": True, "shell running a command": False}
    agents = {s: AgenticProcess(status=s) for s in ("ready.done", "error.turn.limit", "working", "waiting.question", "ready.background")}
    names = [*at_prompt, *agents, "deployed agent"]
    pids = {name: 100 + n for n, name in enumerate(names)}
    states = {
        key: PtyState(pty_key=key, pinned=key[2] == "deployed agent") for key in (("node", "@local", name) for name in names)
    }
    for name, agent in agents.items():
        agent.shell_id = name
    provider = Mock(
        get_pty_shell_pid=lambda node, shell: pids[shell],
        get_pty_foreground_pgid=lambda node, shell: pids[shell] if at_prompt[shell] else 999,
    )
    monkeypatch.setattr(unused.pty_registry, "states", states)
    monkeypatch.setattr(unused, "get_compute_provider", lambda kind: provider)
    monkeypatch.setattr(AgenticProcess, "local_rows", AsyncMock(return_value=list(agents.values())))
    assert await unused._resting_terminals() == {pids[n] for n in ("idle shell", "ready.done", "error.turn.limit")}


@pytest.mark.asyncio
async def test_a_client_counts_while_connected_and_a_hook_report_never(monkeypatch) -> None:
    monkeypatch.setattr(unused, "_last_used", 0.0)
    seen = []

    async def app(scope, receive, send) -> None:
        seen.append(unused._connected)

    for scope in ({"type": "lifespan"}, {"type": "http", "path": DEFAULT_WEBHOOK_PATH}):
        await unused.ClientMiddleware(app)(scope, None, None)
    assert unused._last_used == 0.0
    await unused.ClientMiddleware(app)({"type": "websocket", "path": "/api/v1/connect/ws/x"}, None, None)
    assert seen == [0, 0, 1] and unused._connected == 0 and unused._last_used > 0


@pytest.mark.parametrize("whose", ["mine", "a stranger's, on a reused pid"])
def test_ending_takes_its_own_frontend_along(monkeypatch, tmp_path, whose) -> None:
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    name = get_instance_settings().instance_name if whose == "mine" else "other"
    # As npm and vite look in the process table: npm shows no environment, what runs under it does.
    npm = (
        "import os, subprocess, sys\n"
        f"p = subprocess.Popen([sys.executable, '-c', {SLEEP!r}], env={{**os.environ, 'FLOW_INSTANCE': {name!r}}})\n"
        "print(p.pid, flush=True)\n"
        "p.wait()"
    )
    env = {k: v for k, v in os.environ.items() if k != "FLOW_INSTANCE"}
    frontend = subprocess.Popen([sys.executable, "-c", npm], env=env, stdout=subprocess.PIPE, text=True)
    vite = int(frontend.stdout.readline())
    kill, sent = os.kill, []
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append(sig) if pid == os.getpid() else kill(pid, sig))
    try:
        unused._end(_record(frontend=frontend.pid))
        assert all(psutil.pid_exists(pid) == (whose != "mine") for pid in (frontend.pid, vite))
        assert sent == [signal.SIGTERM]
        rec = registry.read(get_instance_settings().instance_name)
        assert rec.ended_at and rec.backend == rec.frontend == ProcRef()  # a later `kill` finds no pid or port
    finally:
        frontend.kill()
        frontend.wait()
        if psutil.pid_exists(vite):
            kill(vite, signal.SIGKILL)


def test_a_session_is_over_when_only_what_it_left_behind_runs() -> None:
    worker = (
        f"import subprocess, sys; left = subprocess.Popen([sys.executable, '-c', {SLEEP!r}], start_new_session=True)\n"
        "print(left.pid, flush=True); input()"
    )
    code = (
        f"import subprocess, sys; subprocess.run([sys.executable, '-c', {worker!r}], env={AGENT!r})\n"
        f"print('over', flush=True); {SLEEP}"
    )
    backend = subprocess.Popen(
        [sys.executable, "-c", code, "flow_sdk.server.run"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={k: v for k, v in os.environ.items() if k not in AGENT},
    )
    left = int(backend.stdout.readline())
    try:
        assert worker_identity.running(SESSION)
        assert not worker_identity.running(str(uuid.uuid4()))
        backend.stdin.write("\n")
        backend.stdin.flush()
        assert backend.stdout.readline() == "over\n"
        os.kill(left, 0)  # still there, with the session's marker
        assert not worker_identity.running(SESSION)
    finally:
        os.kill(left, signal.SIGKILL)
        backend.kill()
        backend.wait()


needs_bash = pytest.mark.skipif(sys.platform == "win32", reason="a bash script")
TOOLS = {
    "uv": 'env > "$FLOW_HOME/env.tmp"; mv "$FLOW_HOME/env.tmp" "$FLOW_HOME/uv.env"',
    "npm": ":",
    "node": 'printf %s "$1" > "$FLOW_HOME/node.tmp"; mv "$FLOW_HOME/node.tmp" "$FLOW_HOME/vite.started"',
    "lsof": "exit 1",  # nobody listens anywhere
    **dict.fromkeys(("curl", "sleep", "ps"), ":"),
}


def _script(home: Path, *args: str, **env: str) -> str:
    """The script from a repo of its own (it writes an env file beside itself), its HOME and tools stand-ins."""
    for d in ("repo/scripts", "repo/ui", "bin"):
        (home / d).mkdir(parents=True, exist_ok=True)
    shutil.copy(SCRIPT, home / "repo/scripts")
    for tool, does in TOOLS.items():
        (home / "bin" / tool).write_text(f"#!/bin/sh\n{does}\n")
        (home / "bin" / tool).chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k not in AGENT}
    out = subprocess.run(
        ["bash", str(home / "repo/scripts/instance_ctl.sh"), *args],
        env={**base, "HOME": str(home), "FLOW_HOME": str(home), "PATH": f"{home / 'bin'}:{os.environ['PATH']}", **env},
        capture_output=True, text=True, timeout=20,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


@needs_bash
@pytest.mark.parametrize(
    "name, flags, env, before, owner",
    [
        pytest.param("x-71", [], AGENT, None, SESSION, id="an agent's"),
        pytest.param("x-71", ["--keep"], AGENT, None, "", id="an agent's, handed to a person"),
        pytest.param("x-71", [], {worker_identity.MARKER_ENV: SESSION}, None, "", id="a person's, from a Flowpad terminal"),
        pytest.param("x-71", [], AGENT, "", "", id="a person's, relaunched by an agent"),
        pytest.param("oss", [], AGENT, None, "", id="long-lived"),
    ],
)
def test_launch_records_the_session_whose_end_ends_the_instance(tmp_path, name, flags, env, before, owner) -> None:
    record = tmp_path / "instances" / name / "launcher.json"
    if before is not None:
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"name": name, "owner_session": before}))
    _script(tmp_path, "launch", name, "--no-signup", *flags, **env)
    assert json.loads(record.read_text())["owner_session"] == owner
    started = tmp_path / "uv.env"
    while not started.exists():
        time.sleep(0.01)
    assert WORKER_ENV not in started.read_text()  # nobody in a terminal there is a worker


@needs_bash
def test_the_frontend_of_an_instance_has_a_heap_limit(tmp_path) -> None:
    """2026-12-28: six dev servers held 11 GB, most of it garbage node had no reason to collect."""
    _script(tmp_path, "launch", "x-71", "--no-signup")
    started = tmp_path / "vite.started"
    while not started.exists():
        time.sleep(0.01)
    assert started.read_text() == "--max-old-space-size=768"


@needs_bash
def test_gc_keeps_the_data_of_one_that_ended_itself_for_a_week(tmp_path) -> None:
    ended = "2026-12-20T10:00:00Z"
    for name, ended_at, days in (("killed", None, 2), ("ended", ended, 2), ("ended-long-ago", ended, 9)):
        record = tmp_path / "instances" / name / "launcher.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"name": name, "ended_at": ended_at}))
        os.utime(record, (time.time() - days * 86400,) * 2)
    _script(tmp_path, "gc", "--yes")
    assert [d.name for d in (tmp_path / "instances").iterdir()] == ["ended"]
