"""The fast transcript scan: every live session's transcript, compared with what was last consumed.

A session's status, name and live content all follow its transcript file. Nothing tells the server
that file changed except a look at it: the OS file-event service can stop delivering for minutes
(macOS ``fseventsd``, 2026-12-05 — an approved plan stayed "Plan to approve" for 12 minutes), and a
watcher that hears nothing looks the same as a session that wrote nothing.

So every ``FAST_SCAN_SECONDS`` each live session's file is stat-ed against the cursor store
(``registry.needs_catch_up``), and one that grew goes through ``registry.notify_change`` — the same
entry a file event used. The full scan (``transcript_streamer.catch_up.full_scan``, once a minute)
covers every other transcript on the machine.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk import toplog
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.transcript_streamer.registry import transcript_streamer_registry

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

_log = logging.getLogger(__name__)

FAST_SCAN_SECONDS = 5.0


def _can_be_writing() -> QueryFilter:
    """The sessions that have a worker (``ss.has_worker``): a turn in flight or a launch, and a
    terminal session at rest. A chat session at rest has none, and most rows are those."""
    return QueryFilter(match=ExpressionNode(op=QueryOp.OR, operands=[
        ExpressionNode(op=QueryOp.IN, operands=["status", [ss.WORKING, ss.STARTING]]),
        ExpressionNode(op=QueryOp.AND, operands=[
            ExpressionNode(pty_mode=True),
            ExpressionNode(op=QueryOp.IN, operands=["status", list(ss.LIVE_STATUSES)]),
        ]),
    ]))


def _ahead(row: "AgenticProcess") -> Path | None:
    """The session's transcript when it holds more than was last consumed, else None."""
    path = row.transcript_path
    return path if path is not None and transcript_streamer_registry.needs_catch_up(path) else None


_task: asyncio.Task | None = None


async def fast_scan() -> int:
    """Route every live session's transcript that is ahead of its cursor. Returns how many were routed."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415 -- cycle
    from flow_sdk.request_context.foreground import yield_to_foreground  # noqa: PLC0415

    await yield_to_foreground()
    started = time.monotonic()
    rows = await AgenticProcess.local_rows(entities_filter=_can_be_writing())
    routed = 0
    for row in rows:
        await yield_to_foreground()
        try:
            # A harness that mints its session id after launch (codex, opencode) has no file to
            # look at until the process adopts it; its driver finds it.
            if not row.session_id and not row.shell_mode:
                await row.adopt_discovered_session()
            elif row.session_id:
                # A harness that moved its worker to another session id (claude: a resume under
                # another account, a typed ``/branch``) says so itself; the process follows.
                await row.adopt_live_session()
            # Off the loop: a driver may rebuild its transcript to answer (opencode), and the
            # comparison is a stat.
            path = await asyncio.to_thread(_ahead, row)
            if path is None:
                continue
            await transcript_streamer_registry.notify_change(path)
            routed += 1
        except Exception:
            _log.exception("transcript fast scan: process %s failed", row.id)
    if routed:
        toplog.log("pty", "transcript_fast_scan live=%s routed=%s ms=%.0f", len(rows), routed,
                   (time.monotonic() - started) * 1000)
    return routed


async def _loop() -> None:
    from flow_sdk.request_context.foreground import mark_background_task  # noqa: PLC0415

    mark_background_task()
    while True:
        try:
            await fast_scan()
        except asyncio.CancelledError:
            raise
        except Exception:
            _log.exception("transcript fast scan failed")
        await asyncio.sleep(FAST_SCAN_SECONDS)


def start() -> None:
    """Start the scan loop. A second call while it runs does nothing."""
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="transcript-fast-scan")


async def stop() -> None:
    global _task
    task, _task = _task, None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass
