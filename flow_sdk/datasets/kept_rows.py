"""Rows as last parsed, so a read opens only the row folders that changed since the read before it.

Every read still stats every file. What is kept is ONE row's own parse, never an answer about it: whether
its links lead somewhere, its schema's rules and the filter are worked out on each read, since a row of
another dataset can change them.

A kept row is shared by every read that finds it, so only a reader that hands out copies may ask for it
(``Dataset.query`` / ``count``). A method that hands out the rows themselves, and every write, reads the
disk.
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional

#: A row with more than this in its files (a screenshot) is parsed on every read: keeping it keeps its bytes.
ROW_BYTES = 64 * 1024
#: What all kept rows together may take, by ``_weight``. The datasets read longest ago go first.
KEPT_BYTES = 64 * 1024 * 1024
#: A file's times are only as fine as its filesystem's clock (2s on FAT): one that changed this recently can
#: change again and keep its stamp, so its row is not kept yet.
COARSE_NS = 2_000_000_000

_KEPT: "OrderedDict[tuple[str, str], tuple[Any, int, dict[str, tuple[tuple, Any]]]]" = OrderedDict()
_LOCK = threading.Lock()


def _weight(size: int) -> int:
    """About what a parsed row takes in memory (measured: 1.3 to 4.2 times its files)."""
    return 8 * 1024 + 4 * size


def row_stamp(folder: Path | str) -> Optional[tuple[int, int, tuple]]:
    """``(bytes, newest change, every entry)`` of a row folder, no file opened. The kernel's own change time
    is in it, so an edit that keeps a file's size and puts its mtime back still moves it. None when
    stats cannot answer for the content: a link (its target changes elsewhere), a file gone meanwhile."""
    size, newest, entries, todo = 0, 0, [], [str(folder)]
    try:
        while todo:
            with os.scandir(todo.pop()) as found:
                for entry in found:
                    if entry.is_symlink():
                        return None
                    if entry.is_dir():
                        todo.append(entry.path)
                        entries.append((entry.path,))
                        continue
                    st = os.stat(entry.path)
                    size, newest = size + st.st_size, max(newest, st.st_mtime_ns, st.st_ctime_ns)
                    entries.append((entry.path, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    except OSError:
        return None
    return size, newest, tuple(sorted(entries))


def _shape_of(row_type: type) -> Any:
    """What makes two row types read a row alike. Pydantic can build ``RowSpec[I, O, C]`` anew in each thread;
    the shapes in it are the same classes everywhere, and new ones once their schema is applied again."""
    made = row_type.__pydantic_generic_metadata__   # type: ignore[attr-defined]
    return (made["origin"], made["args"]) if made["origin"] else row_type


class KeptRows:
    """One read of a dataset's rows: ``row(folder, parse)`` for each, then ``keep()``."""

    def __init__(self, root: Path, row_type: type, dataset_id: str) -> None:
        self._key, self._shape, self._started = (str(root), dataset_id), _shape_of(row_type), time.time_ns()
        with _LOCK:   # reads of several datasets run at once, and one may be another's linked rows
            held = _KEPT.get(self._key)
        self._before = held[2] if held is not None and held[0] == self._shape else {}
        self._now: dict[str, tuple[tuple, Any]] = {}
        self._taken = 0

    def row(self, folder: Path, parse: Callable[[], Any]) -> Any:
        """The row in ``folder``: as kept while its files stand still, else ``parse()`` -- whose error is the
        caller's, and leaves nothing kept."""
        stamp = row_stamp(folder)   # before the parse: a change during it leaves an old stamp, never a wrong row
        held = self._before.get(folder.name)
        row = held[1] if held is not None and held[0] == stamp else parse()   # no stamp (None) is ever kept
        if stamp is None or stamp[0] > ROW_BYTES or self._started - stamp[1] <= COARSE_NS:
            return row
        if self._taken + _weight(stamp[0]) <= KEPT_BYTES:
            self._now[folder.name] = (stamp, row)
            self._taken += _weight(stamp[0])
        return row

    def keep(self) -> None:
        """This read's rows are the ones the next read starts from; a row that is gone goes with it."""
        with _LOCK:
            _KEPT[self._key] = (self._shape, self._taken, self._now)
            _KEPT.move_to_end(self._key)
            while sum(taken for _, taken, _ in _KEPT.values()) > KEPT_BYTES:
                _KEPT.popitem(last=False)


__all__ = ["KeptRows", "row_stamp"]
