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
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Hashable, TypeVar

from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticProcessContextKey
from flow_sdk.builtin.agentic_process.session_status import CLOSED, is_session_error
from flow_sdk.transcript_analyzer.resolver import transcript_change_signature
from flow_sdk.transcript_analyzer.worker_status import ACTIVE_SECONDS, API_TIMEOUT_SECONDS, WorkerStatus, is_terminal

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


def transcript_path(process: "AgenticProcess") -> Path | None:
    """The process's transcript file, resolving through its driver only when needed."""
    key = _key(process)
    entry = _entries.get(str(process.id))
    if entry is not None and entry[0] == key and (entry[1] is None or entry[1].exists()):
        return entry[1]
    path = process.driver.transcript_path(process)
    is_final = getattr(process.driver, "transcript_is_final", None)
    if _ended(process.status) or (path is not None and is_final is not None and is_final(process, path)):
        _store(_entries, str(process.id), key, path)
    else:
        _entries.pop(str(process.id), None)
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
    """The reads a send makes for each process -- in a thread, so the same cache keys fill off the loop."""
    warmed = 0
    for process in processes:
        if process.hub_route:
            continue
        try:
            status = process.fetch_worker_status()
            process._goal_met()
            process.pending_user_input()
            if status == WorkerStatus.ERROR:
                process._worker_status_detail(status)
            warmed += 1
        except Exception:  # noqa: BLE001 -- one bad transcript never stops the warm-up
            _logger.debug("transcript cache warm-up skipped %s", process.id, exc_info=True)
    return warmed


async def warm() -> int:
    """Fill the caches in the background after startup, newest process first: a restart empties them, and the
    first full send then read every transcript on the loop (8.5 s cold vs 0.6 s warm on 2,814 processes).
    Purely an early read -- every use still checks its file, so correctness is unchanged."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

    started, offset, warmed = time.monotonic(), 0, 0
    while True:
        page = await AgenticProcess.get_all(
            QueryFilter(match={}, order_by=[{"updated_date": "desc"}], limit=_WARM_PAGE, offset=offset)
        )
        if not page:
            break
        warmed += await asyncio.to_thread(_warm_page, page)
        offset += len(page)
        await asyncio.sleep(0)  # let requests run between pages
    _logger.info("transcript cache warmed n=%d ms=%.0f", warmed, (time.monotonic() - started) * 1000)
    return warmed


def clear() -> None:
    """Forget every remembered transcript location, status and read."""
    _entries.clear()
    _terminal_status.clear()
    _reads.clear()
