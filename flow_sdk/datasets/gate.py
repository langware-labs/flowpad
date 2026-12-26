"""Reads of the rows beside a write of them: threads of this process, kept apart per rows folder.

A read job (``reading``) holds every rows folder it opens until it ends -- the dataset asked, and each one
its links or rules lead into (``stores.rows_root`` says which, ``look``). A write checks its rows with
readers around and changes the folder inside ``landing``: it waits for the reads that hold that folder and
new ones wait for it. So a read sees a whole write or none of it, a linked row is never missing while it is
being replaced, and the version a read answers is the version of the rows it read. A dataset nobody is
writing is never waited for.

One write lands at a time, and it holds one folder and asks for nothing else, so no wait can close a circle.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import threading
from pathlib import Path
from typing import Iterator, Optional

_changed = threading.Condition()
#: How many read jobs hold each rows folder now.
_readers: dict[str, int] = {}
#: The rows folder a write is changing now (or waits to change), ``""`` for none.
_landing = ""
#: The rows folders the current read job holds; None outside one.
_held: contextvars.ContextVar[Optional[set[str]]] = contextvars.ContextVar("dataset_rows_held", default=None)


@contextlib.contextmanager
def reading() -> Iterator[None]:
    """One read job: what it opens (``look``) stays as it is until the job ends."""
    held: set[str] = set()
    token = _held.set(held)
    try:
        yield
    finally:
        _held.reset(token)
        with _changed:
            for root in held:
                _readers[root] -= 1
                if not _readers[root]:
                    del _readers[root]
            _changed.notify_all()


def look(root: Path) -> Path:
    """``root``, held by the read job this runs in (outside one: just ``root``)."""
    held = _held.get()
    if held is not None and (key := os.path.realpath(root)) not in held:
        with _changed:
            _changed.wait_for(lambda: _landing != key)
            _readers[key] = _readers.get(key, 0) + 1
        held.add(key)
    return root


@contextlib.contextmanager
def landing(root: Path) -> Iterator[None]:
    """The rows in ``root`` are changed inside: no read job holds them meanwhile."""
    global _landing
    key = os.path.realpath(root)
    with _changed:
        _changed.wait_for(lambda: not _landing)
        _landing = key                                  # a read that opens it from here on waits
    try:
        with _changed:
            _changed.wait_for(lambda: key not in _readers)
        yield
    finally:
        with _changed:
            _landing = ""
            _changed.notify_all()
