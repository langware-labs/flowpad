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
