"""A live session's status follows its transcript through the fast scan, with no file event.

Prod 2026-12-05: macOS stopped delivering file events. A plan approved in the terminal stayed
"Plan to approve" in Needs you for 12 minutes while its worker ran tools, because the status only
moved when an event for the transcript arrived.

No mocks: a real JSONL under the test-sandboxed ``claude_projects_dir``, the real registry, the
real subscriber. Nothing tells the server the file changed; the scan finds out by looking.
"""

from __future__ import annotations

import asyncio
import json
import os
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, transcript_scan
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import _DEBOUNCE_TASKS, PENDING_USER_INPUT_KEY
from flow_sdk.builtin.agentic_process.cli_drivers.claude.driver import ClaudeDriver
from flow_sdk.builtin.shell import Shell
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.transcript_streamer import catch_up
from flow_sdk.transcript_streamer.cursors import TranscriptCursorStore
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry
from tests.unit.conftest import write_claude_transcript
from tests.utils.session_status import live_worker, set_status

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)

_CWD = "/tmp/flowpad-transcript-scan"
_PLAN_CALL = "toolu_plan_0001"


def _append(path: Path, session_id: str, *entries: dict) -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with path.open("a", encoding="utf-8") as fh:
        for entry in entries:
            env = {"sessionId": session_id, "cwd": _CWD, "version": "2.0.0", "uuid": str(uuid.uuid4()), "timestamp": now}
            fh.write(json.dumps({**env, **entry}, separators=(",", ":")) + "\n")


@pytest.fixture()
def cursors(tmp_path, monkeypatch):
    """The cursor store the server attaches at boot: what "ahead of its cursor" is measured against."""
    monkeypatch.setattr(transcript_streamer_registry, "_cursors", TranscriptCursorStore(tmp_path / "cursors.json"))


@pytest.fixture()
def worker_file():
    """Claude's own file naming a worker's session, keyed by pid. Every worker here is this process:
    one left behind says that each later test's sessions moved too."""
    path = get_instance_settings().claude_home / "sessions" / f"{os.getpid()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    yield path
    path.unlink(missing_ok=True)


async def _terminal_session_showing_its_plan() -> tuple[AgenticProcess, Path]:
    """A terminal session whose worker presented a plan: the hook recorded it, the status waits."""
    session_id = str(uuid.uuid4())
    project_dir = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-")
    project_dir.mkdir(parents=True, exist_ok=True)
    path = project_dir / f"{session_id}.jsonl"
    path.write_text("", encoding="utf-8")
    _append(
        path, session_id,
        {"type": "user", "message": {"role": "user", "content": "plan it"}},
        {"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": _PLAN_CALL, "name": "ExitPlanMode", "input": {"plan": "# Plan"}}]}},
    )
    ap = AgenticProcess(id=str(uuid.uuid4()), session_id=session_id, worker_type=WorkerType.CLAUDE_CODE,
                        visible=True, pty_mode=True)
    ap.context_data = {PENDING_USER_INPUT_KEY: {
        "tool_use_id": _PLAN_CALL, "tool_name": "ExitPlanMode", "input": {"plan": "# Plan"}, "offset": 0}}
    set_status(ap, ss.WAITING_PLAN)
    live_worker(ap)
    await ap.save(notify=False)
    return ap, path


async def _settle(ap: AgenticProcess) -> None:
    flush = _DEBOUNCE_TASKS.get(str(ap.id))
    if flush is not None:
        flush.cancel()
        try:
            await flush
        except (asyncio.CancelledError, Exception):
            pass


async def test_a_plan_approved_in_the_terminal_leaves_needs_you_without_a_file_event(initialize_test_db, cursors):
    ap, path = await _terminal_session_showing_its_plan()
    await transcript_scan.fast_scan()  # the server has seen the plan
    stored = await AgenticProcess.get_by_id(ap.id)
    assert (stored.status, stored.needs_you) == (ss.WAITING_PLAN, True), "precondition: it waits for its person"

    # The person approves in the terminal and the worker goes on to run a tool.
    _append(
        path, ap.session_id,
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": _PLAN_CALL, "content": "User has approved your plan."}]}},
        {"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
            {"type": "tool_use", "id": "toolu_bash_0001", "name": "Bash", "input": {"command": "ls"}}]}},
    )

    assert await transcript_scan.fast_scan() == 1
    stored = await AgenticProcess.get_by_id(ap.id)
    assert (stored.status, stored.needs_you) == (ss.WORKING, False), (
        f"the session works on its approved plan but still reads {stored.status!r} in Needs you"
    )

    assert await transcript_scan.fast_scan() == 0, "a transcript that did not grow is not read again"
    await _settle(ap)


async def _worker_moved_to(ap: AgenticProcess, old_path: Path, worker_file: Path) -> str:
    """Claude moved the session's worker (this test process stands in for it) to a new session id:
    a copy of the transcript under the new id, and the worker's own file naming it."""
    new_id = str(uuid.uuid4())
    _append(old_path.with_name(f"{new_id}.jsonl"), new_id,
            {"type": "user", "message": {"role": "user", "content": "go on"}})
    shell = Shell(id=str(uuid.uuid4()), worker_pid=os.getpid())
    await shell.save(notify=False)
    ap.shell_id = shell.id
    await ap.save(notify=False)
    worker_file.write_text(json.dumps({"sessionId": new_id}))
    return new_id


async def test_a_session_claude_moved_to_a_new_id_is_followed(initialize_test_db, cursors, worker_file):
    """Prod 2026-12-09: after a sign-in to another account, ``--resume`` copied each session under a
    new id. The process stayed on the old id, showed a transcript that had stopped, and its next
    resume copied the session again."""
    ap, path = await _terminal_session_showing_its_plan()
    old_id = ap.session_id
    new_id = await _worker_moved_to(ap, path, worker_file)

    await transcript_scan.fast_scan()

    stored = await AgenticProcess.get_by_id(ap.id)
    assert stored.session_id == new_id, f"the worker runs {new_id} but the process still names {old_id}"
    assert stored.transcript_path == path.with_name(f"{new_id}.jsonl")
    await _settle(ap)


def test_a_session_moved_to_the_background_is_followed_once_it_holds_the_conversation(worker_file):
    """Prod 2026-12-30: the left arrow leaves the old id in the worker's file, and names the job that has the
    new one. A question answered there stayed in "Needs you". Until its next message the new session has only
    its title on disk: followed then, an idle session read as working and could not be resumed."""
    old_id, new_id = str(uuid.uuid4()), str(uuid.uuid4())
    job = worker_file.parent.parent / "jobs" / new_id[:8]
    job.mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"sessionId": new_id}))
    worker_file.write_text(json.dumps({"sessionId": old_id, "parkedJobId": job.name}))
    moved = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-") / f"{new_id}.jsonl"
    moved.parent.mkdir(parents=True, exist_ok=True)

    _append(moved, new_id, {"type": "ai-title", "aiTitle": "Plan"})
    assert ClaudeDriver().live_session_id(os.getpid()) == old_id
    _append(moved, new_id, {"type": "user", "message": {"role": "user", "content": "go on"}})
    assert ClaudeDriver().live_session_id(os.getpid()) == new_id


async def test_a_moved_session_another_process_owns_is_not_taken(initialize_test_db, cursors, worker_file):
    ap, path = await _terminal_session_showing_its_plan()
    old_id = ap.session_id
    new_id = await _worker_moved_to(ap, path, worker_file)
    await AgenticProcess(id=str(uuid.uuid4()), session_id=new_id, worker_type=WorkerType.CLAUDE_CODE).save(notify=False)

    await transcript_scan.fast_scan()

    assert (await AgenticProcess.get_by_id(ap.id)).session_id == old_id
    await _settle(ap)


@types.coroutine
def _counted(coro, turns: list):
    """Runs ``coro``; ``turns`` gets one entry each time it gives the event loop back."""
    steps = coro.__await__()
    while True:
        try:
            waits_for = next(steps)
        except StopIteration as done:
            return done.value
        turns.append(waits_for)
        yield waits_for


async def test_a_pass_costs_the_same_however_many_sessions_have_no_file(
    worker_session_stores, initialize_test_db, cursors, monkeypatch
):
    """Prod 2026-12-22: 26 of 92 sessions had no transcript any more. Each cost a look over 3,078
    project folders every 5 s, and each of the 92 came back to the event loop about seven times, so
    a loop that ran late made one pass last 20 s and every status trail by as much."""
    projects, rollouts = worker_session_stores.claude_repo.parent, worker_session_stores.settings.codex_sessions_dir
    rollouts.mkdir(parents=True, exist_ok=True)
    walks: list = []
    scandir, rglob = os.scandir, Path.rglob
    monkeypatch.setattr(os, "scandir", lambda path=".": walks.append(path) or scandir(path))
    monkeypatch.setattr(Path, "rglob", lambda path, pattern: walks.append((path, "rglob")) or rglob(path, pattern))

    gone: list[AgenticProcess] = []

    async def turns_with(more: int) -> int:
        for worker in [WorkerType.CODEX, WorkerType.CLAUDE_CODE] * more:
            shell = Shell(id=str(uuid.uuid4()), worker_pid=os.getpid())
            await shell.save(notify=False)
            gone.append(AgenticProcess(id=str(uuid.uuid4()), session_id=str(uuid.uuid4()), worker_type=worker,
                                       workdir="/repo", pty_mode=True, status=ss.READY, shell_id=shell.id))
            await gone[-1].save(notify=False)
        walks.clear()
        turns: list = []
        assert await _counted(transcript_scan.fast_scan(), turns) == 0
        return len(turns)

    few, many = await turns_with(1), await turns_with(9)
    assert (walks.count(projects), walks.count((rollouts, "rglob"))) == (1, 1), "each store is walked once per pass"
    assert many < few + 9, f"18 more sessions, {many - few} more returns to the event loop"

    # A walk is over with its pass: a file that appears later, where no workdir says, is seen by the next one.
    (projects / "-elsewhere").mkdir()
    write_claude_transcript(projects / "-elsewhere", gone[-1].session_id)
    assert await transcript_scan.fast_scan() == 1
    await _settle(gone[-1])


async def test_one_full_scan_at_a_time(initialize_test_db, cursors):
    """The minute tick does not start a scan while the previous one still runs."""
    first = catch_up.start_full_scan()
    assert first is not None
    assert catch_up.start_full_scan() is None
    await first
    await catch_up.stop_full_scan()
