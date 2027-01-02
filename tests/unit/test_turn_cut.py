"""What cut a turn, noted where it happens (``turn_cut``)."""

import uuid

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, turn_cut
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.utils.session_status import live_worker, set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


async def _working(*, pty_mode: bool) -> AgenticProcess:
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=pty_mode, visible=True, shell_id=str(uuid.uuid4()))
    set_status(proc, ss.WORKING)
    await proc.save(notify=False)
    return proc


@pytest.mark.asyncio
async def test_a_chat_turn_is_the_persons_only_after_stop(initialize_test_db) -> None:
    killed, stopped = await _working(pty_mode=False), await _working(pty_mode=False)
    turn_cut.note_stop(str(stopped.id))
    for proc in (killed, stopped):
        await proc.follow_worker(WorkerStatus.INTERRUPTED, ended=True)
    assert (killed.status, stopped.status) == (ss.interrupted("process_closed"), ss.interrupted("user"))

    turn_cut.note_turn(str(stopped.id))  # the next turn: the old Stop is spent
    assert turn_cut.cause(stopped) == "process_closed"


@pytest.mark.asyncio
async def test_a_live_terminal_worker_was_stopped_by_its_person_and_a_dead_one_waits_for_its_exit(initialize_test_db) -> None:
    alive, dead = await _working(pty_mode=True), await _working(pty_mode=True)
    live_worker(alive)
    dead.worker_proc = {"pid": 1, "started_at": 0.0}
    for proc in (alive, dead):
        await proc.follow_worker(WorkerStatus.INTERRUPTED)
    assert (alive.status, dead.status) == (ss.interrupted("user"), ss.WORKING)
    assert turn_cut.exit_cause(alive) == ("process_closed", True), "gone right after, with no key: it was going down"


@pytest.mark.asyncio
async def test_the_app_closing_outranks_a_stop(initialize_test_db, monkeypatch) -> None:
    proc = await _working(pty_mode=False)
    turn_cut.note_stop(str(proc.id))
    monkeypatch.setattr(turn_cut, "_closing", True)
    await proc.follow_worker(WorkerStatus.INTERRUPTED, ended=True)
    assert proc.status == ss.interrupted("app_closed")


def test_an_old_key_does_not_explain_an_exit(monkeypatch) -> None:
    now = [100.0]
    monkeypatch.setattr(turn_cut.time, "monotonic", lambda: now[0])
    proc = AgenticProcess(id=str(uuid.uuid4()), pty_mode=True, shell_id="s1")
    turn_cut.note_key("s1", b"\x1b")
    now[0] += 10
    assert turn_cut.exit_cause(proc) == ("process_closed", False)
    turn_cut.note_key("s1", b"\x1b")
    assert turn_cut.exit_cause(proc) == ("user", False)


@pytest.mark.asyncio
async def test_closing_mid_turn_is_remembered_until_the_session_opens_again(initialize_test_db) -> None:
    cut, done = await _working(pty_mode=True), await _working(pty_mode=True)
    await done.transition(ss.StatusEvent.TURN_ENDED)
    for proc in (cut, done):
        await proc.transition(ss.StatusEvent.EXIT_REQUESTED)
        await proc.transition(ss.StatusEvent.WORKER_EXITED)
    stored = [await AgenticProcess.get_by_id(p.id) for p in (cut, done)]
    assert [(p.status, p.turn_cut) for p in stored] == [(ss.CLOSED, True), (ss.CLOSED, False)]
    await stored[0].transition(ss.StatusEvent.START_REQUESTED)
    assert (await AgenticProcess.get_by_id(cut.id)).turn_cut is False


@pytest.mark.asyncio
async def test_a_permission_prompt_is_answered_by_a_key_and_never_by_a_message(initialize_test_db) -> None:
    proc = await _working(pty_mode=True)
    live_worker(proc)
    await proc.permission_asked("Bash", {"command": "rm -rf build"})
    held = await proc.prompt("go on")
    assert (held.data["status"], proc.queue.prompts) == ("queued", ["go on"]), "typed, its Enter would say Yes"

    async def after(shell_id: str, key: bytes) -> str:
        await AgenticProcess.permission_key(shell_id, key)
        return (await AgenticProcess.get_by_id(proc.id)).status

    assert await after(proc.shell_id, b"\x1b[B") == ss.WAITING_PERMISSION, "an arrow only moves the choice"
    assert await after("another-terminal", b"\r") == ss.WAITING_PERMISSION
    assert await after(proc.shell_id, b"\r") == ss.WORKING
