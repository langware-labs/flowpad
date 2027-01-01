"""A Claude session nobody uses gives its worker back and keeps everything else.

An idle worker with its helpers holds about 370 MB, and a machine collects them: nineteen held 7 GB on 2026-12-28.
After :data:`REST_HOURS` in which it ran no turn, got no key and was on no screen, its worker ends. What is left is
what a restart of Flowpad leaves: the status (so its place in "Needs you"), the tab and the recording. Opening the
tab or sending it a message brings it back the same way (``AgenticProcess._perform_open``). Both are logged.

:func:`keeps` says when something would be lost by ending it, and then it stays.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

import psutil

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process import worker_identity
from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry
from flow_sdk.request_context.detached import create_detached_task
from flow_sdk.server.memory_probe import process_footprint
from flow_sdk.server.system_heartbeat import register_heartbeat_task

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.compute.providers.desktop.pty_session_manager import PtyState

logger = logging.getLogger(__name__)

#: On the row (``context_data``): how many schedules of its own the worker held at the end of its last turn. They
#: fire only while it runs.
SCHEDULES_KEY = "session_schedules"

#: Awake hours: the monotonic clock stands still while the machine sleeps.
REST_HOURS = 2.0

_used_at: dict[str, float] = {}  # process id -> when it was last seen in use
_resting: asyncio.Task | None = None  # one worker goes down at a time


def note_turn_end(process_id: str) -> None:
    _used_at[process_id] = time.monotonic()


def has_nothing_to_do(process: "AgenticProcess") -> bool:
    """Its worker is up and nothing waits in it: no turn, question, background work, schedule of its own (``/loop``,
    ``CronCreate``) or queued prompt."""
    return (
        ss.worker_up(process.status)
        and not ss.in_turn(process.status)
        and process.status != ss.READY_BACKGROUND
        and not process.background_tasks()
        and not (process.context_data or {}).get(SCHEDULES_KEY)
        and process.queue.is_empty
    )


def keeps(process: "AgenticProcess", terminal: "PtyState | None" = None) -> bool:
    """Something would be lost by ending this session's worker, or somebody looks at it."""
    from flow_sdk.server.routes.websocket import on_screen  # noqa: PLC0415 -- cycle

    terminal = terminal or pty_registry.unpinned().get(process.shell_id)
    return (
        terminal is None  # a deployed agent's
        or terminal.has_unsent_text
        or process._vendor().key != "claude"
        or not process.session_id  # nothing to resume
        or ss.family(process.status) != "ready"  # a turn that failed shows why in its terminal
        or not has_nothing_to_do(process)
        or SCHEDULES_KEY not in (process.context_data or {})  # it never said whether it holds one
        or on_screen(process.id, process.shell_id)
    )


@register_heartbeat_task("rest_idle_sessions")
async def rest_idle_sessions() -> None:
    """One session a minute, the one unused for longest: ending a worker takes longer than this task may."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle

    global _resting
    terminals = pty_registry.unpinned()
    sessions = await AgenticProcess.of_shells(terminals)
    now = time.monotonic()
    for process in sessions:
        terminal = terminals[process.shell_id]
        used_at = now if keeps(process, terminal) else max(_used_at.get(process.id, now), terminal.last_input_at)
        _used_at[process.id] = used_at
    for gone in _used_at.keys() - {process.id for process in sessions}:
        del _used_at[gone]
    longest = min(sessions, key=lambda process: _used_at[process.id], default=None)
    hours = (now - _used_at[longest.id]) / 3600 if longest else 0
    if hours >= REST_HOURS and (_resting is None or _resting.done()):
        _resting = create_detached_task(_rest(longest, hours))


async def _rest(process: "AgenticProcess", hours: float) -> None:
    try:
        held = await asyncio.to_thread(_worker_mb, process)
        if await process.rest():
            logger.info("Session %s (%s) rests after %.1f unused hours: its worker ended, %d MB", process.id, process.name, hours, held)
    except Exception:
        logger.exception("Session %s could not be put to rest", process.id)


def _worker_mb(process: "AgenticProcess") -> int:
    """What the worker and its helpers hold."""
    held = 0
    for each in worker_identity.members(process.worker_proc or {}):
        try:
            held += process_footprint(each.pid)
        except psutil.Error:
            pass
    return held // (1024 * 1024)
