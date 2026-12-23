"""The full scan: once a minute, every transcript under the watched folders that is ahead of its cursor.

The fast scan (``agentic_process/transcript_scan.py``) follows the main transcript of each session that
has a worker. This one is the only look at the rest: a sub-agent's file (it carries its parent's session
id), a session whose worker is gone, and whatever was written while the server was down.

Most transcripts on a machine belong to no process of this instance, so a pass reads only what it needs:

* a folder is listed again only after it changed. Every file is stat-ed on every pass, because a file
  that grows leaves its folder as it was (``_transcripts``);
* a file that moved is read as far as the line that names its session (``_whose``). When no process owns
  that session, and no id-less running process could adopt it, the file only gets its cursor row
  (``registry.mark_consumed``). Any other goes through ``registry.catch_up``: the owner needs the live
  streamer object, and the subscriber's adoption step needs the entries.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

from flow_sdk.flowpad_types.vendors import vendor_for_path
from flow_sdk.server.system_heartbeat import register_heartbeat_task

_log = logging.getLogger(__name__)

# Files whose owners are looked up in one DB round-trip: one ``IN`` query per batch
# instead of one lookup per file.
BATCH_SIZE = 200

# A folder as last listed: its stamp, its subfolders, its transcripts.
_Listing = tuple[tuple[int, ...], tuple[str, ...], tuple[str, ...]]
_listings: dict[str, _Listing] = {}

# A folder's times are only as fine as its filesystem's clock (1s on HFS+, 2s on FAT). One that changed
# this recently can change again and keep its stamp, so its listing is not reused.
_COARSE_MTIME_NS = 2_000_000_000


def _now_ns() -> int:
    """Now, on the clock the kernel stamps folders with. Linux stamps from its tick clock, a few ms behind
    ``time.time_ns()``: a folder changed in the tick a pass started would look older than the pass."""
    coarse = getattr(time, "CLOCK_REALTIME_COARSE", None)
    return time.time_ns() if coarse is None else time.clock_gettime_ns(coarse)


def _list(folder: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The subfolders and the transcripts in one folder. A linked folder is not followed."""
    with os.scandir(folder) as entries:
        found = [(entry.path, entry.is_dir(follow_symlinks=False)) for entry in entries]
    return (
        tuple(path for path, is_dir in found if is_dir),
        tuple(path for path, is_dir in found if not is_dir and path.endswith(".jsonl")),
    )


def _transcripts(roots: list[Path]) -> Iterator[tuple[str, os.stat_result]]:
    """Every ``*.jsonl`` under ``roots`` with its stat, as if every folder were listed.

    Adding, removing or renaming an entry moves its folder's own times, so a folder whose stamp stands
    still has the entries it had. Listing is most of the cost of a pass that asks for all of them.
    """
    global _listings
    started, folders = _now_ns(), [str(root) for root in roots]
    kept: dict[str, _Listing] = {}
    while folders:
        folder = folders.pop()
        try:
            st = os.stat(folder)
            stamp = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)
            listing = _listings.get(folder)
            if listing is None or listing[0] != stamp:
                listing = (stamp, *_list(folder))
        except OSError:
            continue
        if started - max(st.st_mtime_ns, st.st_ctime_ns) > _COARSE_MTIME_NS:
            kept[folder] = listing
        folders.extend(listing[1])
        for path in listing[2]:
            try:
                st = os.stat(path)
            except OSError:
                continue
            yield path, st
    _listings = kept


def _whose(path: Path, homes: Mapping[str, Path]) -> tuple[str, str | None, os.stat_result] | None:
    """Whose transcript this is: its session id, the worker type of a process that could adopt it (its
    ``session_meta`` header offers it), and its stat. None when its head cannot be read."""
    from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile  # noqa: PLC0415

    vendor = vendor_for_path(path, homes)
    if vendor is None:
        return None
    try:
        # Stat BEFORE reading, as in ``registry.notify_change``: a file that grows meanwhile stays pending.
        st = path.stat()
        head = AgentTranscriptFile(worker_type=vendor.key, path=path, head_only=True)
    except Exception:
        return None
    offered = any(getattr(entry, "meta_kind", None) == "session_meta" for entry in head.entries)
    # The path stem stands in for a missing id, also as in ``registry.notify_change``.
    return head.session_id or path.stem, vendor.worker_type if offered else None, st


async def _consume(batch: list[Path], homes: Mapping[str, Path]) -> int:
    """Bring a batch of files up to their cursors: the live path for one that a process owns or could
    adopt, and for one whose head cannot be read (that path reports it); only the cursor row for the
    rest. Returns how many took the live path."""
    from flow_sdk.transcript_streamer import transcript_streamer_registry as registry  # noqa: PLC0415

    whose = await asyncio.to_thread(lambda: [_whose(path, homes) for path in batch])
    owned = await _owned_session_ids(sorted({who[0] for who in whose if who}))
    adoptable = await _adoptable_worker_types() if any(who and who[1] for who in whose) else set()
    live = 0
    for path, who in zip(batch, whose):
        if who and who[0] not in owned and who[1] not in adoptable:
            registry.mark_consumed(path, size=who[2].st_size, mtime_ns=who[2].st_mtime_ns)
            continue
        live += 1
        try:
            await registry.catch_up(path)
        except Exception:
            _log.exception("Transcript streamer catch-up failed for %s", path)
    return live


async def _owned_session_ids(session_ids: list[str]) -> set[str]:
    """The subset of ``session_ids`` some local process row owns — one query
    for the whole batch. The same lookup ``_route_to_ap`` makes per file."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    rows = await AgenticProcess.local_rows(entities_filter=QueryFilter(
        match=ExpressionNode(op=QueryOp.IN, operands=["session_id", session_ids]),
    ))
    return {row.session_id for row in rows if row.session_id}


async def _adoptable_worker_types() -> set[str]:
    """Worker types with an id-less RUNNING process — the precondition of
    ``_adopt_unstamped_session``. A ``session_meta`` file of any other vendor
    cannot be adopted, so it does not need the live path."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.session_status import LIVE_STATUSES  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    # Asked in SQL: nearly every running row has its id, and each row built costs the event loop.
    unstamped = [ExpressionNode(op=QueryOp.IS_NULL, operands=["session_id"]), ExpressionNode(session_id="")]
    rows = await AgenticProcess.local_rows(entities_filter=QueryFilter(match=ExpressionNode(op=QueryOp.AND, operands=[
        ExpressionNode(op=QueryOp.IN, operands=["status", list(LIVE_STATUSES)]),
        ExpressionNode(op=QueryOp.OR, operands=unstamped),
    ])))
    return {str(getattr(row.worker_type, "value", row.worker_type)) for row in rows if row.worker_type}


_FULL_SCAN_TASK: "asyncio.Task | None" = None


async def full_scan() -> None:
    """Consume every transcript under the watched folders that is ahead of its cursor.

    Runs once a minute (``_full_scan_tick``). Live sessions do not wait for it:
    ``agentic_process.transcript_scan`` looks at theirs every few seconds.
    """
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.transcript_streamer import transcript_streamer_registry as registry  # noqa: PLC0415

    settings = get_instance_settings()
    roots = [settings.claude_projects_dir, settings.codex_sessions_dir]

    def _discover() -> tuple[list[Path], int]:
        pending, total = [], 0
        for path, st in _transcripts(roots):
            total += 1
            if registry.needs_catch_up(path, st):
                pending.append(Path(path))
        return pending, total

    pending, total = await asyncio.to_thread(_discover)
    if not pending:
        return
    live = 0
    for start in range(0, len(pending), BATCH_SIZE):
        try:
            live += await _consume(pending[start : start + BATCH_SIZE], settings.vendor_homes)
        except Exception:
            # Owners unknown, so no cursor moved: the next scan meets this batch again.
            _log.exception("Transcript streamer catch-up: owner lookup failed")
    await registry.flush_cursors()
    _log.info("Transcript streamer catch-up: %d of %d JSONL(s) changed, %d delivered", len(pending), total, live)


def start_full_scan() -> "asyncio.Task | None":
    """Start a full scan; None while the previous one is still running (one at a time)."""
    global _FULL_SCAN_TASK
    if _FULL_SCAN_TASK is not None and not _FULL_SCAN_TASK.done():
        return None
    _FULL_SCAN_TASK = asyncio.create_task(full_scan(), name="transcript-full-scan")
    return _FULL_SCAN_TASK


async def stop_full_scan() -> None:
    """Cancel a running scan."""
    global _FULL_SCAN_TASK
    task, _FULL_SCAN_TASK = _FULL_SCAN_TASK, None
    if task is None:
        return
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


@register_heartbeat_task("transcript_full_scan")
async def _full_scan_tick() -> None:
    """Once a minute: start the scan and return (it outlives the heartbeat's per-task budget).

    Not before the first bootstrap has been served: on a fresh instance the first scan meets the
    whole CLI history, and it must not compete with the cold-start bootstrap.
    """
    from flow_sdk.server.routes.bootstrap import first_bootstrap_served  # noqa: PLC0415

    if first_bootstrap_served.is_set():
        start_full_scan()
