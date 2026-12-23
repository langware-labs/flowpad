"""Who a session's worker is, saved on its row — so any later look at it is certain.

The row keeps ``{pid, sid, started_at, of, instance}`` (``AgenticProcess.worker_proc``; ``of`` is the
session's process id, ``instance`` the Flowpad instance whose backend started the worker):

* ``alive`` — the same worker still runs: its pid exists AND started at the saved time. A reused pid
  is some other program, never this worker.
* ``kill_session`` — end the worker and everything it left behind. A tool whose worker died lives on
  with init as its parent, so it is found three ways in one scan: the worker's OS session (``sid``),
  the marker every worker's environment carries (``MARKER_ENV``; macOS hides it for system binaries
  such as ``bash``), and the descendants this backend noted while the worker lived
  (``note_descendants``). Only processes started at or after the worker are touched, so a reused
  number never takes a stranger down; ``terminate_tree`` then ends them and their children.
* A worker of ANOTHER instance is never ended. An instance started on a copy of this one's data has
  the same rows, and those rows name this instance's live workers: they are not its leftovers.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
from typing import TYPE_CHECKING, NamedTuple

import psutil

from flow_sdk.instance_settings import ENV_FLOW_INSTANCE, get_instance_settings
from flow_sdk.instances.liveness import BACKEND_MARKER
from flow_sdk.instances.procs import terminate_tree
from flow_sdk.utils.environment import WORKER_ENV

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

logger = logging.getLogger(__name__)

FIELD = "worker_proc"
#: Set on every worker (``apply_worker_env``) to its session's process id; its tools inherit it.
MARKER_ENV = "FLOWPAD_WORKER_OF"
#: psutil create_time is a float; two reads of one process agree well inside this.
_SAME_START = 0.5


class NotedWorker(NamedTuple):
    """A worker this backend started, and every process seen under it."""

    ident: dict
    seen: dict[int, float]


#: Per session process id: its worker and every process seen under it, while the worker lives (in memory only).
_SEEN: dict[str, NotedWorker] = {}


def _same(pid: int, started_at: float) -> psutil.Process | None:
    """The process *pid* if it is the one that started at *started_at* (not a reused number)."""
    try:
        p = psutil.Process(pid)
        return p if abs(p.create_time() - started_at) < _SAME_START else None
    except psutil.Error:
        return None


def _sid(pid: int) -> int | None:
    """*pid*'s session id — None on Windows, which has no sessions; the worker is then found by its
    marker and what was noted under it."""
    getsid = getattr(os, "getsid", None)
    return getsid(pid) if getsid else None


def _instance() -> str:
    """The instance this backend serves — the one every worker it starts carries in ``FLOW_INSTANCE``."""
    return get_instance_settings().instance_name


def _env(p: psutil.Process) -> dict:
    """*p*'s environment, empty when it cannot be read (macOS hides a system binary's)."""
    try:
        return p.environ()
    except (psutil.Error, OSError):
        return {}


def identify(pid: int, of: str | None = None) -> dict | None:
    """The identity of a running *pid* (the worker of process *of*), or None when it is already gone."""
    try:
        return {
            "pid": pid,
            "sid": _sid(pid),
            "started_at": psutil.Process(pid).create_time(),
            "of": of,
            "instance": _instance(),
        }
    except (ProcessLookupError, psutil.Error, OSError):
        return None


def alive(ident: dict | None) -> bool:
    """The saved worker itself still runs (not a reused pid)."""
    return bool(ident) and _same(ident["pid"], ident["started_at"]) is not None


def _is_backend(p: psutil.Process) -> bool:
    try:
        return BACKEND_MARKER in " ".join(p.cmdline())
    except psutil.Error:
        return False


def running(of: str) -> bool:
    """A worker of session *of* runs, whichever instance started it: a process with the session's marker, under a
    backend without it. What a closed session left behind has the marker too, but no backend above it."""
    def of_session(p: psutil.Process) -> bool:
        env = _env(p)
        return env.get(WORKER_ENV) == "1" and env.get(MARKER_ENV) == of

    for p in psutil.process_iter():
        try:
            if of_session(p) and any(_is_backend(above) and not of_session(above) for above in p.parents()):
                return True
        except psutil.Error:
            continue
    return False


def _get_parent_process_id(p: psutil.Process, start_of: dict[int, float]) -> int:
    """*p*'s parent pid, or 0 if it started after *p* (Windows reused a dead parent's pid) or is gone."""
    try:
        ppid = p.ppid()
    except psutil.Error:
        return 0
    return ppid if start_of.get(ppid, math.inf) <= start_of.get(p.pid, -math.inf) else 0


def note_descendants() -> None:
    """Note what every live worker runs now (the recovery watchdog's tick): one process scan for all."""
    if not _SEEN:
        return
    # Read off the process, never ``p.info``: psutil shares it with every scan running at the same time.
    procs = list(psutil.process_iter())
    start_of: dict[int, float] = {}
    for p in procs:
        try:
            start_of[p.pid] = p.create_time()
        except psutil.Error:
            continue
    children: dict[int, list[psutil.Process]] = {}
    for p in procs:
        children.setdefault(_get_parent_process_id(p, start_of), []).append(p)
    for ident, seen in _SEEN.values():
        if not alive(ident):
            continue
        stack = [ident["pid"]]
        while stack:
            for child in children.get(stack.pop(), []):
                if child.pid not in seen:
                    try:
                        seen[child.pid] = child.create_time()
                    except psutil.Error:
                        continue
                stack.append(child.pid)
        for pid in [pid for pid, started in seen.items() if _same(pid, started) is None]:
            del seen[pid]  # finished tools are not kept


def _members(ident: dict) -> list[psutil.Process]:
    """The worker's session, every process carrying its marker, and what was noted under it — all
    started at or after the worker, none of another instance."""
    sid, since, of = ident.get("sid"), ident.get("started_at"), ident.get("of")
    if since is None or (sid is not None and sid == _sid(0)):
        return []  # never this backend's own session
    mine = _instance()
    if ident.get("instance", mine) != mine:
        return []  # another instance's worker, named by a row copied from it
    seen = _SEEN[of].seen if of in _SEEN else {}
    found = []
    for p in psutil.process_iter():
        try:
            started = p.create_time()
            if started < since - _SAME_START:
                continue
            env = _env(p)
            if env.get(ENV_FLOW_INSTANCE, mine) != mine:
                continue  # a row written before ``instance`` was saved: the process itself says whose it is
            if (
                (p.pid in seen and abs(seen[p.pid] - started) < _SAME_START)
                or (sid and _sid(p.pid) == sid)
                or (of and env.get(MARKER_ENV) == of)
            ):
                found.append(p)
        except (ProcessLookupError, PermissionError, OSError, psutil.Error):
            continue
    return found


def kill_session(ident: dict | None) -> int:
    """End the worker's session and what it left behind. Returns how many processes were found."""
    if not ident:
        return 0
    members = _members(ident)
    _SEEN.pop(ident.get("of") or "", None)
    if members:
        killed, _survivors, _refused = terminate_tree(members)
        logger.info("worker_identity: ended session %s (%d processes)", ident.get("sid"), len(killed))
    return len(members)


async def record(process: "AgenticProcess", pid: int | None) -> None:
    """Save who the worker is: one field, the rest of the row untouched."""
    of = getattr(process, "id", None)
    ident = identify(pid, of) if pid else None
    if ident and of:
        _SEEN[of] = NotedWorker(ident, {})
    elif of:
        _SEEN.pop(of, None)
    process.worker_proc = ident
    if of and hasattr(process, "_db"):
        await process._db.update_existing_data_field(process.id, process.type, FIELD, ident)


async def end(process: "AgenticProcess") -> None:
    """The worker is gone or must go: end what it left behind, then forget it."""
    if (ident := getattr(process, "worker_proc", None)) is not None:
        await asyncio.to_thread(kill_session, ident)
        await record(process, None)


async def forget(process: "AgenticProcess", worker: object = None) -> None:
    """A turn's worker is done. One killed by a signal ended nothing it started, so its session goes too."""
    returncode = getattr(getattr(worker, "_proc", None), "returncode", None)
    if returncode is not None and returncode < 0:
        await end(process)
    elif getattr(process, "worker_proc", None) is not None:
        await record(process, None)
