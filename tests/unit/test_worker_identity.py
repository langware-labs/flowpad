"""A session's worker is known by ``{pid, sid, started_at}``: a restart or an exit can tell it alive, end it
with everything it left behind, and never touch a stranger that got the same pid."""

import os
import signal
import subprocess
import sys
import uuid
from types import SimpleNamespace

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


def _spawn_worker(of: str = "p1", **extra_env: str) -> tuple[subprocess.Popen, int]:
    env = {**os.environ, worker_identity.MARKER_ENV: of, **extra_env}
    worker = subprocess.Popen(
        [sys.executable, "-c", _WORKER_WITH_TOOL], stdout=subprocess.PIPE, text=True, start_new_session=True, env=env
    )
    return worker, int(worker.stdout.readline())


def _kill_leftovers(*pids: int) -> None:
    for pid in pids:
        if not _gone(pid):
            psutil.Process(pid).kill()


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
async def test_another_process_scan_at_the_same_time_hides_no_tool(monkeypatch) -> None:
    """psutil shares its Process objects between scans, and each scan replaces their ``info``."""
    real = psutil.process_iter

    def overlapped(*args):
        for p in real(*args):
            p.info = {"name": "from another scan"}
            yield p

    worker, tool = _spawn_worker()
    process = SimpleNamespace(id="p1", worker_proc=None)
    try:
        await worker_identity.record(process, worker.pid)
        monkeypatch.setattr(psutil, "process_iter", overlapped)
        worker_identity.note_descendants()
        assert tool in worker_identity._SEEN["p1"].seen
        assert worker_identity.kill_session(process.worker_proc) >= 2  # the worker and its tool
        assert worker.wait(timeout=5) is not None and _gone(tool)
    finally:
        worker_identity._SEEN.pop("p1", None)
        _kill_leftovers(worker.pid, tool)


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
        ident = {
            **worker_identity.identify(stranger.pid),
            "started_at": psutil.Process(stranger.pid).create_time() + 60,
        }
        assert not worker_identity.alive(ident)
        assert worker_identity.kill_session(ident) == 0
        assert stranger.poll() is None
    finally:
        stranger.kill()
        stranger.wait()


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
        assert (stored.status, stored.worker_proc) == (ss.interrupted("app_closed"), None)
    finally:
        if worker.poll() is None:
            worker.kill()


async def _pty_exits(monkeypatch, proc, exit_code: int) -> None:
    """The terminal reports its worker's exit; returns once the row is written."""
    from flow_sdk.builtin.agentic_process import agentic_process as ap

    coros = []
    monkeypatch.setattr(ap.asyncio, "run_coroutine_threadsafe", lambda coro, loop: coros.append(coro))
    proc._make_pty_exit_callback()(exit_code)
    await coros[0]


@pytest.mark.asyncio
async def test_a_killed_terminal_worker_ends_its_turn_and_its_tools(initialize_test_db, monkeypatch) -> None:
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=True, visible=True, shell_id=str(uuid.uuid4()))
    worker, tool = _spawn_worker(proc.id)
    set_status(proc, ss.WORKING)
    await proc.save(notify=False)
    await worker_identity.record(proc, worker.pid)
    worker_identity.note_descendants()  # the recovery watchdog's tick, while the worker lives

    os.kill(worker.pid, signal.SIGKILL)
    worker.wait()
    await _pty_exits(monkeypatch, proc, -signal.SIGKILL)

    psutil.wait_procs([psutil.Process(tool)], timeout=2) if not _gone(tool) else None
    assert _gone(tool)
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.worker_proc) == (ss.interrupted("process_closed"), None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "before,exit_code,key,after,cut",
    [
        (ss.WORKING, 143, b"", ss.interrupted("process_closed"), False),  # Claude answers a kill from outside with 128+15
        (ss.WORKING, 0, b"/exit\r", ss.CLOSED, True),  # typed in the first seconds of a session
        (ss.WORKING, 0, b"", ss.interrupted("process_closed"), False),  # Copilot answers a kill from outside with 0
        (ss.WORKING, 0, b"\x1b[I", ss.interrupted("process_closed"), False),  # the terminal reporting focus is no key
        (ss.interrupted("user"), 0, b"\x03", ss.CLOSED, True),  # Ctrl-C twice: the turn, then the worker
        (ss.READY_DONE, 0, b"", ss.CLOSED, False),
        (ss.WORKING, 1, b"", ss.ERROR_CRASHED, False),
        (ss.READY, 0, b"", ss.ERROR_CRASHED, False),  # gone before it took any turn: a failed start
    ],
)
async def test_how_a_terminal_worker_that_exits_leaves_its_session(
    initialize_test_db, monkeypatch, before, exit_code, key, after, cut
) -> None:
    """A prompt stream still waiting on the turn holds its lock; the exit must end it, or the session
    reads ``working`` again with no worker."""
    import asyncio

    from flow_sdk.builtin.agentic_process import agentic_process as ap

    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=True, visible=True, shell_id=str(uuid.uuid4()))
    set_status(proc, before)
    await proc.save(notify=False)
    turn = asyncio.create_task(asyncio.Event().wait())
    monkeypatch.setitem(ap._PTY_PROMPT_TURNS, proc.id, turn)
    if before == ss.READY_DONE:
        monkeypatch.setattr(ap, "INSTANT_EXIT_WINDOW_SECONDS", 0.0)
    ap.turn_cut.note_key(proc.shell_id, key)
    await _pty_exits(monkeypatch, proc, exit_code)

    assert turn.cancelled()
    stored = await AgenticProcess.get_by_id(proc.id)
    assert (stored.status, stored.turn_cut) == (after, cut)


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
    patch_build_spawn(
        monkeypatch, ClaudeCLIStreamWorker, [sys.executable, str(cli)], env=dict(os.environ), stdin="hi\n"
    )
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, visible=True)
    set_status(proc, ss.READY)
    await proc.save(notify=False)
    seen: list = []
    monkeypatch.setattr(worker_identity, "record", _spy(worker_identity.record, seen))
    await headless_turn.run_headless_turn(
        NS(name="claude"),
        proc,
        ClaudeCLIStreamWorker(),
        prompt="hi",
        context=base.AgenticContext(workdir=str(tmp_path)),
        logger=logging.getLogger(__name__),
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


@pytest.mark.parametrize(
    "saved_instance", [{"instance": "the-other-instance"}, {}], ids=["row names the instance", "row from before it did"]
)
@pytest.mark.asyncio
async def test_boot_on_a_copy_of_another_instances_data_leaves_its_live_worker_alone(
    initialize_test_db, saved_instance
) -> None:
    """A copy of prod's data has prod's rows, and those name prod's live workers (2026-12-20: each boot
    of such a copy ended prod's working sessions)."""
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=False, visible=True)
    worker, tool = _spawn_worker(proc.id, FLOW_INSTANCE="the-other-instance")
    try:
        set_status(proc, ss.WORKING)
        await proc.save(notify=False)
        await worker_identity.record(proc, worker.pid)
        theirs = {k: v for k, v in proc.worker_proc.items() if k != "instance"} | saved_instance
        await proc._db.update_existing_data_field(proc.id, proc.type, worker_identity.FIELD, theirs)

        worker_identity._SEEN.clear()  # the copy's backend noted nothing
        await reconcile_orphaned_workers()

        assert worker.poll() is None and not _gone(tool)
    finally:
        _kill_leftovers(worker.pid, tool)
        worker.wait()
