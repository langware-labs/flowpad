"""Who a session's worker is, saved on its row — so any later look at it is certain.

A worker is one OS session: the chat worker is started with ``start_new_session`` and the terminal
worker is its PTY's session leader, so the worker and every tool it runs share its session id. The
row keeps ``{pid, sid, started_at}`` (``AgenticProcess.worker_proc``). With that:

* ``alive`` — the same worker still runs: its pid exists AND started at the saved time. A reused pid
  is some other program, never this worker.
* ``kill_session`` — end the worker and everything it left behind (a tool whose parent died lives on
  with init as parent, but keeps the session id). Only processes in that session that started at or
  after the worker are touched, so a reused number never takes a stranger down.
"""

from __future__ import annotations

import logging
import os
import signal
from typing import TYPE_CHECKING

import psutil

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

logger = logging.getLogger(__name__)

FIELD = "worker_proc"
#: Seconds a TERM gets before KILL. A worker writing its last line ends well inside it.
_GRACE = 1.0
#: psutil create_time is a float; two reads of one process agree well inside this.
_SAME_START = 0.5


def identify(pid: int) -> dict | None:
    """The identity of a running *pid*, or None when it is already gone."""
    try:
        return {"pid": pid, "sid": os.getsid(pid), "started_at": psutil.Process(pid).create_time()}
    except (ProcessLookupError, psutil.Error, OSError):
        return None


def alive(ident: dict | None) -> bool:
    """The saved worker itself still runs (not a reused pid)."""
    if not ident:
        return False
    try:
        return abs(psutil.Process(ident["pid"]).create_time() - ident["started_at"]) < _SAME_START
    except (psutil.Error, KeyError, TypeError):
        return False


def _members(ident: dict) -> list[psutil.Process]:
    sid, since = ident.get("sid"), ident.get("started_at")
    if not sid or since is None or sid == os.getsid(0):
        return []  # never this backend's own session
    found = []
    for p in psutil.process_iter(["create_time"]):
        try:
            if p.pid != os.getpid() and os.getsid(p.pid) == sid and p.info["create_time"] >= since - _SAME_START:
                found.append(p)
        except (ProcessLookupError, PermissionError, OSError, psutil.Error):
            continue
    return found


def kill_session(ident: dict | None) -> int:
    """TERM, then KILL, the worker's session. Returns how many processes were found in it."""
    if not ident:
        return 0
    members = _members(ident)
    for p in members:
        try:
            p.send_signal(signal.SIGTERM)
        except psutil.Error:
            pass
    _gone, left = psutil.wait_procs(members, timeout=_GRACE)
    for p in left:
        try:
            p.send_signal(signal.SIGKILL)
        except psutil.Error:
            pass
    if members:
        logger.info("worker_identity: ended session %s (%d processes, %d killed)", ident.get("sid"), len(members), len(left))
    return len(members)


async def record(process: "AgenticProcess", pid: int | None) -> None:
    """Save who the worker is: one field, the rest of the row untouched."""
    ident = identify(pid) if pid else None
    process.worker_proc = ident
    if getattr(process, "id", None) and hasattr(process, "_db"):
        await process._db.update_existing_data_field(process.id, process.type, FIELD, ident)


async def forget(process: "AgenticProcess") -> None:
    if getattr(process, "worker_proc", None) is not None:
        await record(process, None)

