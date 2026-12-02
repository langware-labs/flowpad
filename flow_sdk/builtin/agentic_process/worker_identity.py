"""Who a session's worker is, saved on its row — so any later look at it is certain.

The row keeps ``{pid, sid, started_at, of}`` (``AgenticProcess.worker_proc``):

* ``alive`` — the same worker still runs: its pid exists AND started at the saved time. A reused pid
  is some other program, never this worker.
* ``kill_session`` — end the worker and everything it left behind. A tool whose worker died lives on
  with init as its parent, so it is found three ways: the worker's OS session (``sid``), the marker
  every worker's environment carries (``MARKER_ENV``; macOS hides it for system binaries such as
  ``bash``), and the worker's descendants this backend noted while it lived (``note_descendants``).
  Only processes started at or after the worker are touched, so a reused number never takes a
  stranger down.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from typing import TYPE_CHECKING

import psutil

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

logger = logging.getLogger(__name__)

FIELD = "worker_proc"
#: Set on every worker (``apply_worker_env``) to its session's process id; its tools inherit it.
MARKER_ENV = "FLOWPAD_WORKER_OF"
#: Seconds a TERM gets before KILL. A worker writing its last line ends well inside it.
_GRACE = 1.0
#: psutil create_time is a float; two reads of one process agree well inside this.
_SAME_START = 0.5


def identify(pid: int, of: str | None = None) -> dict | None:
    """The identity of a running *pid* (the worker of process *of*), or None when it is already gone."""
    try:
        return {"pid": pid, "sid": os.getsid(pid), "started_at": psutil.Process(pid).create_time(), "of": of}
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


#: Workers this backend started, and the processes seen under each (pid -> start time). A tool the
#: CLI put in a session of its own is found by its parent only while the worker lives; noted here,
#: it is still known once the worker is gone. In memory: a dead backend's tools are found by
#: ``_members`` on the worker that outlived it.
_SEEN: dict[tuple[int, float], dict[int, float]] = {}


def _key(ident: dict) -> tuple[int, float]:
    return ident["pid"], ident["started_at"]


def note_descendants() -> None:
    """Note every live worker's descendants now (the recovery watchdog's tick)."""
    for key, seen in list(_SEEN.items()):
        try:
            worker = psutil.Process(key[0])
            if abs(worker.create_time() - key[1]) >= _SAME_START:
                continue
            for child in worker.children(recursive=True):
                seen[child.pid] = child.create_time()
        except psutil.Error:
            continue


def _seen_members(ident: dict) -> list[psutil.Process]:
    found = []
    for pid, started in _SEEN.get(_key(ident), {}).items():
        try:
            p = psutil.Process(pid)
            if abs(p.create_time() - started) < _SAME_START:
                found += [p, *p.children(recursive=True)]
        except psutil.Error:
            continue
    return found


def _members(ident: dict) -> list[psutil.Process]:
    """The worker's session, plus every process carrying its marker (a tool the CLI started in a session
    of its own). Only processes started at or after the worker: a reused number is never one of them."""
    sid, since, of = ident.get("sid"), ident.get("started_at"), ident.get("of")
    if since is None or sid == os.getsid(0):
        return []  # never this backend's own session
    found = []
    for p in psutil.process_iter(["create_time"]):
        try:
            if p.pid == os.getpid() or p.info["create_time"] < since - _SAME_START:
                continue
            if (sid and os.getsid(p.pid) == sid) or (of and p.environ().get(MARKER_ENV) == of):
                found.append(p)
        except (ProcessLookupError, PermissionError, OSError, psutil.Error):
            continue
    return found


def kill_session(ident: dict | None) -> int:
    """TERM, then KILL, the worker's session. Returns how many processes were found in it."""
    if not ident:
        return 0
    tree = []
    if alive(ident):  # a live worker (an orphan found at boot) still links every tool it started
        try:
            tree = psutil.Process(ident["pid"]).children(recursive=True)
        except psutil.Error:
            pass
    found = [*_members(ident), *_seen_members(ident), *tree]
    by_pid = {p.pid: p for p in found if p.pid != os.getpid()}
    _SEEN.pop(_key(ident), None)
    members = list(by_pid.values())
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
    ident = identify(pid, getattr(process, "id", None)) if pid else None
    if ident:
        _SEEN.setdefault(_key(ident), {})
    elif (old := getattr(process, "worker_proc", None)) and "pid" in old:
        _SEEN.pop(_key(old), None)
    process.worker_proc = ident
    if getattr(process, "id", None) and hasattr(process, "_db"):
        await process._db.update_existing_data_field(process.id, process.type, FIELD, ident)


async def forget(process: "AgenticProcess", worker: object = None) -> None:
    """The worker is done. One killed by a signal ends nothing it started, so its session goes too."""
    ident = getattr(process, "worker_proc", None)
    if ident is None:
        return
    returncode = getattr(getattr(worker, "_proc", None), "returncode", None)
    if returncode is not None and returncode < 0:
        await asyncio.to_thread(kill_session, ident)
    await record(process, None)

