"""A restart resumes the session that holds the conversation, not the one it was moved from.

Prod 2026-12-30: the left arrow on an empty prompt moved a Claude conversation to a new session id.
Claude wrote ``continued-in`` as the last word of the old transcript and saved the rest of the day
under the new id. The Flowpad restart then launched ``claude --resume <old id>``: the tab came back a
day behind and called its own work "another session".

The rows below have the shape Claude Code 2.1.358 wrote in that run. No worker runs here: this is
the launch after a restart, so nothing live can report the move.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.instance_settings import get_instance_settings

_CWD = "/tmp/flowpad-restart-moved-session"


def _write(path: Path, *rows: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")


def _message(session_id: str, text: str) -> dict:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {"type": "user", "message": {"role": "user", "content": text}, "sessionId": session_id, "cwd": _CWD,
            "version": "2.1.358", "uuid": str(uuid.uuid4()), "timestamp": now}


async def _resumed_after_restart(old_id: str) -> str:
    """The session the launch after a restart resumes, for a process that names ``old_id``."""
    process = AgenticProcess(id=str(uuid.uuid4()), session_id=old_id, worker_type=WorkerType.CLAUDE_CODE,
                             visible=True, pty_mode=True, workdir=_CWD)
    await process.adopt_continued_session()
    flags = process._finalized_restart_cli_options()._emit_flags()
    assert "--resume" in flags, f"precondition: the launch resumes a session: {flags}"
    return flags[flags.index("--resume") + 1]


def _moved_session(*said_since: dict) -> tuple[str, str]:
    """A conversation Claude moved to a new id, and what was said in the old one after that."""
    old_id, new_id = str(uuid.uuid4()), str(uuid.uuid4())
    project_dir = get_instance_settings().claude_projects_dir / _CWD.replace("/", "-")
    _write(
        project_dir / f"{old_id}.jsonl",
        _message(old_id, "yesterday's work"),
        {"type": "continued-in", "timestamp": "2026-12-30T08:26:05.804Z", "sessionId": old_id,
         "continuedInSessionId": new_id},
        *[{**row, "sessionId": old_id} for row in said_since],
    )
    _write(
        project_dir / f"{new_id}.jsonl",
        {"type": "derived-from", "v": 1, "sessionId": new_id,
         "sessions": [{"type": "claude_code_session", "id": old_id}]},
        _message(new_id, "today's work"),
    )
    return old_id, new_id


async def test_a_restart_resumes_the_session_the_conversation_was_continued_in(initialize_test_db):
    old_id, new_id = _moved_session()

    resumed = await _resumed_after_restart(old_id)

    assert resumed == new_id, (
        f"the restart resumes {resumed}, the session the conversation left; today's work is in {new_id}"
    )


async def test_a_session_used_again_after_the_move_stays(initialize_test_db):
    """Resumed on the old id and talked to there, the old session is the newer one."""
    old_id, _ = _moved_session(_message("", "back on the old one"))

    assert await _resumed_after_restart(old_id) == old_id
