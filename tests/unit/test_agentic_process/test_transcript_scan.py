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
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess, transcript_scan
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process.agentic_process import _DEBOUNCE_TASKS, PENDING_USER_INPUT_KEY
from flow_sdk.builtin.shell import Shell
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.transcript_streamer import catch_up
from flow_sdk.transcript_streamer.cursors import TranscriptCursorStore
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry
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


async def _worker_moved_to(ap: AgenticProcess, old_path: Path) -> str:
    """Claude moved the session's worker (this test process stands in for it) to a new session id:
    a copy of the transcript under the new id, and the worker's own file naming it."""
    new_id = str(uuid.uuid4())
    _append(old_path.with_name(f"{new_id}.jsonl"), new_id,
            {"type": "user", "message": {"role": "user", "content": "go on"}})
    shell = Shell(id=str(uuid.uuid4()), worker_pid=os.getpid())
    await shell.save(notify=False)
    ap.shell_id = shell.id
    await ap.save(notify=False)
    sessions = get_instance_settings().claude_home / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f"{os.getpid()}.json").write_text(json.dumps({"sessionId": new_id}))
    return new_id


async def test_a_session_claude_moved_to_a_new_id_is_followed(initialize_test_db, cursors):
    """Prod 2026-12-09: after a sign-in to another account, ``--resume`` copied each session under a
    new id. The process stayed on the old id, showed a transcript that had stopped, and its next
    resume copied the session again."""
    ap, path = await _terminal_session_showing_its_plan()
    old_id = ap.session_id
    new_id = await _worker_moved_to(ap, path)

    await transcript_scan.fast_scan()

    stored = await AgenticProcess.get_by_id(ap.id)
    assert stored.session_id == new_id, f"the worker runs {new_id} but the process still names {old_id}"
    assert stored.transcript_path == path.with_name(f"{new_id}.jsonl")
    await _settle(ap)


async def test_a_moved_session_another_process_owns_is_not_taken(initialize_test_db, cursors):
    ap, path = await _terminal_session_showing_its_plan()
    old_id = ap.session_id
    new_id = await _worker_moved_to(ap, path)
    await AgenticProcess(id=str(uuid.uuid4()), session_id=new_id, worker_type=WorkerType.CLAUDE_CODE).save(notify=False)

    await transcript_scan.fast_scan()

    assert (await AgenticProcess.get_by_id(ap.id)).session_id == old_id
    await _settle(ap)


async def test_one_full_scan_at_a_time(initialize_test_db, cursors):
    """The minute tick does not start a scan while the previous one still runs."""
    first = catch_up.start_full_scan()
    assert first is not None
    assert catch_up.start_full_scan() is None
    await first
    await catch_up.stop_full_scan()
