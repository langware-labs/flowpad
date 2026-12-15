"""A session's worker is known by ``{pid, sid, started_at}``: a restart or an exit can tell it alive, end it
with everything it left behind, and never touch a stranger that got the same pid."""

import os
import signal
import subprocess
import sys
import uuid
from collections import Counter
from types import SimpleNamespace
from unittest.mock import MagicMock

import psutil
import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, worker_identity
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.server.pty_recovery import reconcile_orphaned_workers
from tests.utils.session_status import set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

# A worker that starts a tool in a session of its own (as the Claude CLI does) and is then killed: the
# tool lives on, reparented to init, found only by the marker it inherited.
_WORKER_WITH_TOOL = (
    "import subprocess, time; t = subprocess.Popen(['sleep', '60'], start_new_session=True); "
    "print(t.pid, flush=True); time.sleep(60)"
)


def _spawn_worker(of: str = "p1") -> tuple[subprocess.Popen, int]:
    env = {**os.environ, worker_identity.MARKER_ENV: of}
    worker = subprocess.Popen([sys.executable, "-c", _WORKER_WITH_TOOL], stdout=subprocess.PIPE, text=True,
                              start_new_session=True, env=env)
    return worker, int(worker.stdout.readline())


def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.asyncio
async def test_a_killed_workers_orphaned_tool_is_ended_with_its_session() -> None:
    worker, tool = _spawn_worker()
    process = SimpleNamespace(id="p1", worker_proc=None)
    await worker_identity.record(process, worker.pid)
    ident = process.worker_proc
    assert worker_identity.alive(ident)
    worker_identity.note_descendants()  # the recovery watchdog's tick, while the worker lives

    os.kill(worker.pid, signal.SIGKILL)
    worker.wait()
    assert not worker_identity.alive(ident) and not _gone(tool), "precondition: the tool outlived its worker"

    assert worker_identity.kill_session(ident) == 1  # the tool, in its own session
    psutil.wait_procs([psutil.Process(tool)], timeout=2) if not _gone(tool) else None
    assert _gone(tool)


@pytest.mark.asyncio
async def test_without_sessions_as_on_windows_a_worker_is_known_and_ended_by_its_marker(monkeypatch) -> None:
    monkeypatch.delattr(os, "getsid")  # Windows has no os.getsid; starting Claude raised on it (0.2.287)
    worker, tool = _spawn_worker()
    process = SimpleNamespace(id="p1", worker_proc=None)
    await worker_identity.record(process, worker.pid)
    ident = process.worker_proc
    assert ident and ident["sid"] is None and worker_identity.alive(ident)

    try:
        assert worker_identity.kill_session(ident) >= 1  # found by its marker (macOS hides a system sleep's env)
        assert worker.wait(timeout=5) is not None
    finally:
        if not _gone(tool):
            psutil.Process(tool).kill()


def test_a_reused_pid_is_not_the_worker_and_is_never_touched() -> None:
    stranger = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        ident = {**worker_identity.identify(stranger.pid), "started_at": psutil.Process(stranger.pid).create_time() + 60}
        assert not worker_identity.alive(ident)
        assert worker_identity.kill_session(ident) == 0
        assert stranger.poll() is None
    finally:
        stranger.kill()
        stranger.wait()


def test_a_circle_of_parent_pids_is_walked_once(monkeypatch) -> None:
    """Windows reuses pids, so a worker can look like the child of its own tool:

    100 (worker) -> 101 -> 102, 103
                 -> 104 -> 100      (104 started after 100: a reused pid, not 100's parent)
    """
    parent_of = {101: 100, 104: 100, 102: 101, 103: 101, 100: 104}
    started = {100: 1.0, 101: 2.0, 104: 2.0, 102: 3.0, 103: 3.0}

    def process(pid: int) -> SimpleNamespace:
        info = {"ppid": parent_of[pid], "create_time": started[pid]}
        return SimpleNamespace(pid=pid, info=info, create_time=lambda: started[pid])

    visits: Counter[int] = Counter()

    def visit(pid: int) -> bool:
        visits[pid] += 1
        assert visits[pid] == 1, f"pid {pid} walked twice: {dict(visits)}"  # else the walk never ends
        return False

    seen = MagicMock()
    seen.__contains__.side_effect = visit  # the walk asks `pid not in seen` once per visit
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [process(pid) for pid in started])
    monkeypatch.setattr(worker_identity, "alive", lambda ident: True)
    worker = worker_identity.NotedWorker(ident={"pid": 100, "started_at": 1.0}, seen=seen)
    monkeypatch.setattr(worker_identity, "_SEEN", {"p1": worker})

    worker_identity.note_descendants()

    assert visits == {101: 1, 102: 1, 103: 1, 104: 1}  # 100 is where the walk starts, never a child


@pytest.mark.asyncio
async def test_boot_ends_a_chat_worker_that_outlived_the_backend(initialize_test_db) -> None:
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, visible=True)
    worker, tool = _spawn_worker(proc.id)
    try:
        set_status(proc, ss.WORKING)
        await proc.save(notify=False)
        await worker_identity.record(proc, worker.pid)

        worker_identity._SEEN.clear()  # a new backend noted nothing: the live orphan's own tree must do
        await reconcile_orphaned_workers()

        worker.wait(timeout=5)
        psutil.wait_procs([psutil.Process(tool)], timeout=2) if not _gone(tool) else None
        assert _gone(tool)
        stored = await AgenticProcess.get_by_id(proc.id)
        assert (stored.status, stored.worker_proc) == (ss.READY_INTERRUPTED, None)
    finally:
        if worker.poll() is None:
            worker.kill()


@pytest.mark.asyncio
async def test_a_killed_terminal_worker_ends_its_turn_and_its_tools(initialize_test_db, monkeypatch) -> None:
    from flow_sdk.builtin.agentic_process import agentic_process as ap

    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=True, visible=True, shell_id=str(uuid.uuid4()))
    worker, tool = _spawn_worker(proc.id)
    set_status(proc, ss.WORKING)
    await proc.save(notify=False)
    await worker_identity.record(proc, worker.pid)
    worker_identity.note_descendants()  # the recovery watchdog's tick, while the worker lives
    coros = []
    monkeypatch.setattr(ap.asyncio, "run_coroutine_threadsafe", lambda coro, loop: coros.append(coro))

    os.kill(worker.pid, signal.SIGKILL)
    worker.wait()
    proc._make_pty_exit_callback()(-signal.SIGKILL)
    await coros[0]

    psutil.wait_procs([psutil.Process(tool)], timeout=2) if not _gone(tool) else None
    assert _gone(tool)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.worker_proc) == (ss.READY_INTERRUPTED, None)


@pytest.mark.asyncio
async def test_a_chat_worker_killed_before_its_first_line_ends_its_turn_and_its_tool(
    initialize_test_db, monkeypatch, tmp_path
) -> None:
    """The worker dies before writing anything, and the tool it started (in a session of its own) still
    holds its stdout open. The turn must end anyway, and the tool with it."""
    import asyncio
    import logging
    from types import SimpleNamespace as NS

    from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver as base
    from flow_sdk.builtin.agentic_process.cli_drivers import headless_turn
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import ClaudeCLIStreamWorker
    from tests.utils.fake_cli import patch_build_spawn

    tool_pid, noted = tmp_path / "tool.pid", tmp_path / "noted"
    (cli := tmp_path / "claude.py").write_text(
        "import os, signal, subprocess, sys, time\n"
        "t = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"  # inherits stdout
        f"open({str(tool_pid)!r}, 'w').write(str(t.pid))\n"
        f"while not os.path.exists({str(noted)!r}): time.sleep(0.05)\n"  # the watchdog saw the tool
        "os.kill(os.getpid(), signal.SIGKILL)\n"
    )
    patch_build_spawn(monkeypatch, ClaudeCLIStreamWorker, [sys.executable, str(cli)], env=dict(os.environ), stdin="hi\n")
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, visible=True)
    set_status(proc, ss.READY)
    await proc.save(notify=False)
    seen: list = []
    monkeypatch.setattr(worker_identity, "record", _spy(worker_identity.record, seen))
    await headless_turn.run_headless_turn(
        NS(name="claude"), proc, ClaudeCLIStreamWorker(), prompt="hi",
        context=base.AgenticContext(workdir=str(tmp_path)), logger=logging.getLogger(__name__),
    )
    while not tool_pid.exists() or not tool_pid.read_text():
        await asyncio.sleep(0.05)
    worker_identity.note_descendants()  # the recovery watchdog's tick, while the worker lives
    noted.touch()
    from flow_sdk.builtin.agentic_process import agentic_process as ap

    await asyncio.wait_for(ap._PROMPT_TASKS[proc.id], 10)  # the whole turn, its end bookkeeping included

    assert seen and seen[0] is not None, "the worker was known before it wrote anything"
    tool = int(tool_pid.read_text())
    psutil.wait_procs([psutil.Process(tool)], timeout=2) if not _gone(tool) else None
    assert _gone(tool)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert stored.status != ss.WORKING and stored.worker_proc is None


def _spy(real, seen):
    async def record(process, pid):
        seen.append(pid)
        await real(process, pid)

    return record
