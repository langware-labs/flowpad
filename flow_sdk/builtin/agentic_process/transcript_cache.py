"""Each process's transcript location, remembered between serializations.

Every ``AgenticProcess`` serialization derives ``worker_status`` from its
transcript, and every driver found that file by searching the filesystem — on
the event loop, once per process per response (RCA 2026-09-16: a 235-process
list blocked the loop for 3.4s). A resolved location is reused while nothing it
was resolved from has changed, if the process is terminal (no worker is left to
move its transcript) or the driver declares the path final
(``transcript_is_final``: the session's own record, which a live turn only
appends to). Everything else resolves every time, exactly as before.

Module-level, not on the entity: each request re-hydrates processes from the DB.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Hashable, TypeVar

from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticProcessContextKey
from flow_sdk.builtin.agentic_process.session_status import CLOSED, is_session_error
from flow_sdk.transcript_analyzer.resolver import transcript_change_signature
from flow_sdk.transcript_analyzer.worker_status import ACTIVE_SECONDS, API_TIMEOUT_SECONDS, WorkerStatus, is_terminal
from flow_sdk.utils.shared_walk import shared_walks

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess



def _ended(status: str | None) -> bool:
    """No worker is left to append to the transcript."""
    return status == CLOSED or is_session_error(status)


# Far above any real process count; a backstop against unbounded growth, not a policy.
_MAX_ENTRIES = 4096

_entries: dict[str, tuple[tuple[str, ...], Path | None]] = {}
# A finished process's worker status: no worker is left to append to its transcript, so a final status never
# changes. A status that is not final yet is not kept: the same tail reads INACTIVE once the file has aged.
_terminal_status: dict[str, tuple[tuple[str, ...], object]] = {}


def _key(process: "AgenticProcess") -> tuple[str, ...]:
    """Every input a driver resolves from: a change to any of them is a miss."""
    started_at = (process.context_data or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
    return (
        str(process.worker_type or ""),
        process.session_id or "",
        process.workdir or "",
        str(started_at or ""),
        process.status or "",
    )


def _store(cache: dict, process_id: str, key: tuple[str, ...], value: object) -> None:
    """Remember ``value`` under ``key``; full, the oldest entry goes (never the whole cache at once)."""
    if len(cache) >= _MAX_ENTRIES:
        cache.pop(next(iter(cache)))
    cache[process_id] = (key, value)


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


_MAY_SEARCH: ContextVar[bool] = ContextVar("transcript_may_search", default=True)


def may_search() -> bool:
    """Whether a driver resolving a transcript may search its whole session store for it. False
    only inside ``transcript_path`` on the event loop, after a search for this process found
    nothing: the driver then looks only where the process says the file is."""
    return _MAY_SEARCH.get()


def transcript_path(process: "AgenticProcess") -> Path | None:
    """The process's transcript file, resolving through its driver only when needed.

    A search that found nothing is remembered too. Until the process changes, a reader on the
    event loop then resolves with ``may_search()`` false: a session that has not written yet
    was searched for on every serialization, one stat per session folder each time (prod
    2026-12-13: 2,860 folders, 8,007 slow reads). A reader in a thread still searches, and
    what it finds is remembered: the fast scan (``transcript_scan``) does that for every
    session with a worker.
    """
    pid, key = str(process.id), _key(process)
    entry = _entries.get(pid)
    if entry is not None and entry[0] != key:
        entry = None
    if entry is not None and entry[1] is not None and entry[1].exists():
        return entry[1]
    missed = entry is not None and entry[1] is None
    if missed and _ended(process.status):
        return None
    token = _MAY_SEARCH.set(not (missed and _on_event_loop()))
    try:
        path = process.driver.transcript_path(process)
    finally:
        _MAY_SEARCH.reset(token)
    is_final = getattr(process.driver, "transcript_is_final", None)
    if _ended(process.status) or path is None or (is_final is not None and is_final(process, path)):
        _store(_entries, pid, key, path)
    else:
        _entries.pop(pid, None)
    return path


def terminal_status(process: "AgenticProcess", discover: "Callable[[], object]") -> object:
    """A finished process's status from its transcript, discovered once per key; a live one, every time."""
    if not _ended(process.status):
        return discover()
    key = _key(process)
    entry = _terminal_status.get(str(process.id))
    if entry is not None and entry[0] == key:
        return entry[1]
    value = discover()
    if not isinstance(value, WorkerStatus) or is_terminal(value):
        _store(_terminal_status, str(process.id), key, value)
    return value


def invalidate(process_id: str | None) -> None:
    """Forget one process's remembered transcript location and status."""
    if process_id is not None:
        _entries.pop(str(process_id), None)
        _terminal_status.pop(str(process_id), None)


#: Past both time windows a tail read keys on (still being written, a prompt left unanswered), a transcript reads
#: the same until it changes.
_SETTLED_SECONDS = max(ACTIVE_SECONDS, API_TIMEOUT_SECONDS)
# path -> (change signature, {what: result})
_reads: dict[str, tuple[tuple, dict]] = {}
T = TypeVar("T")


def settled_read(path: Path, what: Hashable, read: Callable[[], T]) -> T:
    """``read()`` of ``path``, computed once while the file is settled and unchanged; a live file reads every time.
    The serializer reads every process's transcript on every send, and nearly all of them are long finished."""
    signature = transcript_change_signature(path)
    if signature is None or time.time() - signature[1] / 1e9 <= _SETTLED_SECONDS:
        return read()
    key = str(path)
    entry = _reads.get(key)
    if entry is None or entry[0] != signature:
        entry = (signature, {})
        _store(_reads, key, signature, entry[1])
    results = entry[1]
    if what not in results:
        results[what] = read()
    return results[what]


_logger = logging.getLogger(__name__)
_WARM_PAGE = 50


def _warm_page(processes: list) -> int:
    warmed = 0
    with shared_walks():
        for process in processes:
            try:
                process.warm_transcript_reads()
                warmed += 1
            except Exception:  # noqa: BLE001 -- one bad transcript never stops the warm-up
                _logger.debug("transcript cache warm-up skipped %s", process.id, exc_info=True)
    return warmed


async def warm() -> int:
    """Fill the caches a restart emptied, in the background, newest process first: the reads run in a thread,
    and every use still checks its file, so a warm entry is never a wrong one."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    started, warmed = time.monotonic(), 0
    rows = await AgenticProcess.get_all_rows(())
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    ids = [r["id"] for r in sorted(rows, key=lambda r: r["updated_date"] or oldest, reverse=True)]
    for n in range(0, len(ids), _WARM_PAGE):
        page = await AgenticProcess.get_all(
            QueryFilter(match=ExpressionNode(op=QueryOp.IN, operands=["id", ids[n : n + _WARM_PAGE]]))
        )
        warmed += await asyncio.to_thread(_warm_page, page)
    _logger.info("transcript cache warmed n=%d ms=%.0f", warmed, (time.monotonic() - started) * 1000)
    return warmed


# process id -> the key ``warm_for`` last read it under
_warmed: dict[str, tuple[tuple[str, ...], None]] = {}


async def warm_for(payload: object) -> None:
    """Before a response is built: the transcripts of its sessions nothing has read yet are read in a thread.

    Building the response reads each session's transcript on the event loop. Remembered, that is a lookup;
    not yet remembered (after a restart, until ``warm`` reaches it) it is a search of every session folder,
    and every terminal waited behind it (prod 2026-12-06: 151 such reads, 18 s of the loop in two minutes).
    Same reads, same answer -- made before the loop needs them, not on it.
    """
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

    unread = []
    for group in payload.values() if isinstance(payload, dict) else (payload,):
        for p in group if isinstance(group, (list, tuple)) else (group,):
            if not isinstance(p, AgenticProcess) or p.hub_route:
                continue
            pid, key = str(p.id), _key(p)
            # Once per key: a live session's location is not remembered, and reading it here again
            # for every response would be the same search twice.
            if (_entries.get(pid) or _warmed.get(pid) or (None,))[0] != key:
                _store(_warmed, pid, key, None)
                unread.append(p)
    if unread:
        await asyncio.to_thread(_warm_page, unread)


def clear() -> None:
    """Forget every remembered transcript location, status and read."""
    _entries.clear()
    _terminal_status.clear()
    _reads.clear()
    _warmed.clear()
