"""Derive a :class:`WorkerStatus` from the tail of a JSONL transcript.

The scan is identical for every vendor that writes an append-only JSONL: stat
the file, decide whether it is still being written, read the last window, walk
it backwards, and hand each parsed object to a vendor ``classify`` callback
until one of them claims it. Only ``classify`` is vendor knowledge, so only
``classify`` lives in the vendor package.

Codex, Copilot and OpenCode each carried this scan. Copilot's and OpenCode's
were byte-identical; codex's spelled the stale-file case as a ``fallback``
variable plus a ``break`` rather than an inline conditional, which produces the
same answer by a longer route.

NOT the same as ``flow_sdk.transcript_analyzer.worker_status._tail_status``. That one is
claude's, reached by a different call path, and it uses an *expanding* read
(4 KB growing to 2 MB) because a single oversized assistant line can strand the
signal it needs. Do not fold the two together.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from flow_sdk.transcript_analyzer.worker_status import ACTIVE_SECONDS, StatusDetail, WorkerStatus

#: How much of the file's tail to read first. A vendor status line is small and
#: near the end, so this window answers almost always.
TAIL_BYTES = 64 * 1024

#: One oversized line (a megabyte of command output) can fill that window and
#: leave nothing to classify. Only then the tail is read once more, this wide.
TAIL_MAX_BYTES = 2 * 1024 * 1024

#: ``ACTIVE_SECONDS`` (re-exported from ``worker_status``) — an mtime within
#: that many seconds means the session is still being written. Past it, a
#: non-terminal status is reported as INACTIVE rather than as whatever the last
#: line happened to say. Deliberately the SAME threshold claude uses: two
#: declarations would let the vendors disagree about when a worker goes stale.
#: ``TAIL_BYTES`` is NOT shared — 64 KB here vs claude's 4 KB expanding scan is
#: a real algorithmic difference.

#: ``(parsed_line) -> (status, is_terminal)``. ``status is None`` means "this
#: line says nothing about status, keep walking backwards". ``is_terminal``
#: means the status is final and must be reported even for a stale file.
Classifier = Callable[[dict[str, Any]], "tuple[WorkerStatus | None, bool]"]


def _windows(size: int, first: int = TAIL_BYTES, widest: int = TAIL_MAX_BYTES) -> list[int]:
    """The usual tail, then a wider one — only when the first held no answer and there is more file to read."""
    return list(dict.fromkeys(min(size, limit) for limit in (first, max(first, widest))))


def _rows_backwards(file_path: Path, size: int, window: int) -> Iterator[tuple[int, dict[str, Any]]]:
    """``(offset, parsed line)`` of the file's last ``window`` bytes, newest first. The read happens here,
    not at the first step, so an unreadable file raises ``OSError`` to the caller."""
    with file_path.open("rb") as handle:
        handle.seek(size - window)
        chunk = handle.read()

    def rows() -> Iterator[tuple[int, dict[str, Any]]]:
        end = size - window + len(chunk)
        for line in reversed(chunk.split(b"\n")):
            offset = end - len(line)
            end = offset - 1
            try:
                raw = json.loads(line.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                # A blank line, or the first one split by seeking into the tail.
                continue
            if isinstance(raw, dict):
                yield offset, raw

    return rows()


def tail_status(
    path: str | Path,
    classify: Classifier,
    *,
    tail_bytes: int = TAIL_BYTES,
    max_bytes: int = TAIL_MAX_BYTES,
    active_seconds: int = ACTIVE_SECONDS,
    capability_kind: str = "",
) -> WorkerStatus:
    """Walk a JSONL transcript's tail backwards and classify the newest signal.

    Returns ``INITIALIZING`` when the file is missing, unreadable, or holds
    nothing parseable — all three mean "no evidence yet", which is different
    from "evidence that nothing is happening".

    ``capability_kind`` names the harness CLI that wrote the file, so a terminal
    "requires a newer version" error can mark that CLI as too old.

    A classifier that keeps state across lines may carry ``exhausted()``: its
    answer when a window ran out before it reached a verdict. It is terminal.
    """
    file_path = Path(path)
    try:
        stat = file_path.stat()
    except OSError:
        return WorkerStatus.INITIALIZING

    is_active = (time.time() - stat.st_mtime) <= active_seconds
    exhausted = getattr(classify, "exhausted", None)
    saw_parseable = False
    for window in _windows(stat.st_size, tail_bytes, max_bytes):
        try:
            rows = _rows_backwards(file_path, stat.st_size, window)
        except OSError:
            return WorkerStatus.INITIALIZING

        for _offset, raw in rows:
            saw_parseable = True
            status, terminal = classify(raw)
            if status is None:
                continue
            if terminal:
                if status is WorkerStatus.ERROR and capability_kind:
                    # A vendor refusing this CLI as too old marks it for update.
                    from flow_sdk.core.capabilities.latest_version import note_session_error  # noqa: PLC0415

                    note_session_error(capability_kind, json.dumps(raw, ensure_ascii=False))
                return status
            # Newest status wins, but only counts as live while the file is fresh.
            return status if is_active else WorkerStatus.INACTIVE

        held = exhausted() if exhausted is not None else None
        if held is not None:
            return held

    if not saw_parseable:
        return WorkerStatus.INITIALIZING
    return WorkerStatus.UNKNOWN if is_active else WorkerStatus.INACTIVE



def tail_rows(path: str | Path) -> Iterator[dict[str, Any]]:
    """The parsed lines of the file's tail, newest first; none when it cannot be read."""
    file_path = Path(path)
    try:
        size = file_path.stat().st_size
        rows = _rows_backwards(file_path, size, min(size, TAIL_BYTES))
    except OSError:
        return
    yield from (raw for _offset, raw in rows)


def tail_error_detail(
    path: str | Path,
    prompt_type: str,
    said: Callable[[dict[str, Any]], "tuple[str, str | None] | None"] = lambda _raw: None,
) -> StatusDetail | None:
    """What the CLI said about the newest turn's failure, for the vendors whose transcript is our own tee.

    ``said`` reads the vendor's own error line into ``(sentence, code)``. It wins over the ``flowpad.error``
    the tee writes after it, which often says only "exited with code 1". The walk stops at the line typed
    ``prompt_type``: an error describes the turn it happened in.
    """
    file_path = Path(path)
    tee: StatusDetail | None = None
    try:
        size = file_path.stat().st_size
        for window in _windows(size):
            tee = None
            for offset, raw in _rows_backwards(file_path, size, window):
                if raw.get("type") == prompt_type:
                    return tee
                # The line's offset names it: stable across re-reads of an append-only file, new for a new failure.
                found = said(raw)
                if found and found[0]:
                    return StatusDetail(found[0], str(offset), found[1])
                if tee is None and raw.get("type") == "flowpad.error" and raw.get("message"):
                    tee = StatusDetail(str(raw["message"]), str(offset))
    except OSError:
        return None
    return tee
