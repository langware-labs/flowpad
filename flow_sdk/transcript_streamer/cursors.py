"""TranscriptCursorStore — persisted per-file consumption state for the
transcript streamer.

Maps transcript JSONL path → ``[size, mtime_ns, checkpoint]``: the file's stat the
last time the streamer fully consumed it, and the ``TranscriptCheckpoint`` to go on
from when it has grown. The startup catch-up walk consults the stat to
skip files that haven't changed since they were last consumed. Without it the
registry's offsets are in-memory only, so every fresh process re-parsed the
user's entire CLI history (thousands of JSONLs) from byte 0 on boot. A file no
process owns has no checkpoint: an owner it gets later needs its history.

Persistence is best-effort: ``update()`` marks the store dirty in memory and
``flush()`` writes the whole map atomically (tmp + rename). A lost flush
costs only a re-parse of recently-active files on the next boot —
subscribers are idempotent, so over-delivery is safe. ``flush()`` does
synchronous I/O; call it via ``asyncio.to_thread`` from async code.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
from collections.abc import Iterable
from pathlib import Path

from flow_sdk.transcript_analyzer.checkpoint import TranscriptCheckpoint

_log = logging.getLogger(__name__)


class TranscriptCursorStore:
    """Dirty-tracked ``path → (size, mtime_ns, checkpoint?)`` map backed by one JSON file."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._cursors: dict[str, tuple] = {}
        # Files handed to an owner who may still work on them: their (size, mtime_ns) then.
        self._delivered: dict[str, tuple[int, int]] = {}
        self._dirty = False
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._cursors = {
                str(k): (int(v[0]), int(v[1]), *v[2:])
                for k, v in raw.items()
            }
        except FileNotFoundError:
            pass
        except Exception as exc:
            # Corrupt store — start empty; the next catch-up re-parses and rebuilds it.
            _log.warning("transcript cursors: failed to load %s (%s); starting empty", self._path, exc)
            self._cursors = {}

    def is_consumed(self, file: Path, *, size: int, mtime_ns: int) -> bool:
        """True when the file is byte-identical to the state last consumed or delivered."""
        key = str(file)
        # Asked from worker threads: ``settle`` writes the row before it drops the delivered state.
        return (size, mtime_ns) in (self._delivered.get(key), self._cursors.get(key, ())[:2])

    def deliver(self, file: Path, *, size: int, mtime_ns: int) -> None:
        """*file* was handed on as it was at this stat. Its row follows with :meth:`settle`."""
        self._delivered[str(file)] = (size, mtime_ns)

    def is_settled(self, file: Path) -> bool:
        return str(file) not in self._delivered

    def settle(self, file: Path, checkpoint: TranscriptCheckpoint | None = None) -> None:
        """What was delivered of *file* is consumed."""
        if not self.is_settled(file):
            size, mtime_ns = self._delivered[str(file)]
            self.update(file, size=size, mtime_ns=mtime_ns, checkpoint=checkpoint)
            del self._delivered[str(file)]

    def checkpoint(self, file: Path) -> TranscriptCheckpoint | None:
        """Where to take the file up again; None when it has to be read from its start."""
        for saved in self._cursors.get(str(file), ())[2:]:
            try:
                return TranscriptCheckpoint.model_validate(saved)
            except ValueError:
                _log.debug("transcript cursors: unreadable checkpoint for %s", file, exc_info=True)
        return None

    def update(
        self, file: Path, *, size: int, mtime_ns: int, checkpoint: TranscriptCheckpoint | None = None
    ) -> None:
        """Record *file* as consumed at this stat. Without a *checkpoint* the one it has stays."""
        key = str(file)
        row = self._cursors.get(key, ())
        saved = (checkpoint.model_dump(mode="json", exclude_defaults=True),) if checkpoint is not None else row[2:]
        value = (size, mtime_ns, *saved)
        if row != value:
            self._cursors[key] = value
            self._dirty = True

    def drop_deleted(self, folders: Iterable[Path]) -> None:
        """Forget the files under *folders* that no longer exist. A folder that is missing or
        empty (a drive that is away) keeps its rows. Synchronous, one ``stat`` per row."""
        present = []
        for folder in folders:
            with contextlib.suppress(OSError):
                if os.listdir(folder):
                    present.append(f"{folder}{os.sep}")
        for key in list(self._cursors):
            if not key.startswith(tuple(present)):
                continue
            try:
                os.stat(key)
            except FileNotFoundError:
                self._cursors.pop(key, None)
                self._dirty = True
            except OSError:
                pass  # not readable now is not deleted

    def flush(self) -> None:
        """Atomic write-if-dirty. Synchronous — run via ``asyncio.to_thread``."""
        if not self._dirty:
            return
        self._dirty = False
        snapshot = dict(self._cursors)  # copied in one step: the event loop may add a row meanwhile
        try:
            tmp = self._path.with_suffix(self._path.suffix + ".tmp")
            tmp.write_text(json.dumps(snapshot), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            self._dirty = True
            _log.warning("transcript cursors: flush to %s failed: %s", self._path, exc)

    def __len__(self) -> int:
        return len(self._cursors)
