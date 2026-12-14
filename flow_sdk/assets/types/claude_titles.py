"""Incremental Claude title metadata reader, independent of application entities."""
from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import RLock


@dataclass(frozen=True)
class ClaudeTitle:
    title: str
    explicit: bool
    revision: str
    sequence: int


@dataclass
class _Cursor:
    identity: tuple[int, int]
    size: int = 0
    mtime: int = 0
    offset: int = 0
    automatic: ClaudeTitle | None = None
    explicit: ClaudeTitle | None = None


_cursors: OrderedDict[str, _Cursor] = OrderedDict()
#: Room for every session on a heavy machine (a cursor is a few ints and two titles). Fewer than the
#: sessions listed together and a listing evicts each cursor before its next read: every listing
#: then re-reads every transcript whole (3,399 sessions, 11 GB: 6-9s per listing instead of 0.1s).
_MAX_CURSORS = 50_000
_lock = RLock()
_CHUNK = 1 << 20
#: Shared tail of the two markers, ``"ai-title"`` and ``"custom-title"``: one literal ``find`` is a
#: memchr-speed scan, where a regex alternation walks the bytes several times slower.
_TAIL = b'-title"'


def _read_titles(cursor: _Cursor, lines: bytes, base: int, stat) -> None:
    """Fold the title records among ``lines`` (complete lines starting at file offset ``base``) into
    ``cursor``, in file order; only lines naming a marker are decoded."""
    at = lines.find(_TAIL)
    while at != -1:
        if not (lines.endswith(b'"ai', 0, at) or lines.endswith(b'"custom', 0, at)):
            at = lines.find(_TAIL, at + 1)
            continue
        start = lines.rfind(b'\n', 0, at) + 1
        stop = lines.find(b'\n', at) + 1  # ``lines`` ends with a newline
        at = lines.find(_TAIL, stop)
        try:
            raw = json.loads(lines[start:stop])
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        found = title_from_record(raw)
        if found is None:
            continue
        title, explicit = found
        value = ClaudeTitle(title, explicit, f'{stat.st_ino}:{base + stop}:{title}', stat.st_mtime_ns)
        if explicit:
            cursor.explicit = value
        else:
            cursor.automatic = value


def title_from_record(raw: dict) -> tuple[str, bool] | None:
    """The ``(title, explicit)`` a transcript record carries, or ``None``."""
    explicit = raw.get('type') == 'custom-title'
    title = raw.get('customTitle' if explicit else 'aiTitle')
    if raw.get('type') not in ('ai-title', 'custom-title') or not isinstance(title, str) or not title.strip():
        return None
    return title, explicit


def read_claude_title(path: str | Path) -> ClaudeTitle | None:
    """Scan once, then consume complete appended lines; manual names always win.

    Missing files keep the cached last good value. Replacement/truncation starts
    a fresh scan. An incomplete final line remains unread until its newline.
    The bounded cache stores only title metadata, never conversation content.
    """
    path = Path(path).resolve()
    key = str(path)
    with _lock:
        cursor = _cursors.get(key)
        try:
            stat = path.stat()
            identity = (stat.st_dev, stat.st_ino)
            if cursor is None or cursor.identity != identity or stat.st_size < cursor.size or (
                stat.st_size == cursor.size and stat.st_mtime_ns != cursor.mtime
            ):
                cursor = _Cursor(identity)
            with path.open('rb') as stream:
                stream.seek(cursor.offset)
                # Whole chunks, searched for the two markers in C: a first read of a long transcript
                # was a Python loop over every line, holding the GIL for seconds per listing.
                pending = b''
                while chunk := stream.read(_CHUNK):
                    buf = pending + chunk
                    end = buf.rfind(b'\n') + 1
                    pending = buf[end:]
                    if end:
                        _read_titles(cursor, buf[:end], cursor.offset, stat)
                        cursor.offset += end
            cursor.size, cursor.mtime = stat.st_size, stat.st_mtime_ns
            _cursors[key] = cursor
            _cursors.move_to_end(key)
            while len(_cursors) > _MAX_CURSORS:
                _cursors.popitem(last=False)
        except OSError:
            pass
        return (cursor.explicit or cursor.automatic) if cursor else None
