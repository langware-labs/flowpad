"""Which background tasks did the PERSON start? Read from Claude's transcript.

A ``!`` command the person runs that outlasts Claude's 120s limit is moved to the
background, and Claude's ``Stop`` hook lists it beside the worker's own work. It is
not the worker's: one left hanging (a login waiting on a browser) must not keep a
finished session out of "Needs you". Claude announces it in the person's own
``<bash-stdout>`` line, never in a tool result. Same offset / held-back partial
line idea as ``goal.py``: each call reads only what was appended.
"""

from __future__ import annotations

import re
from pathlib import Path

_MAX_ENTRIES = 4096
_LINE = b'"content":"<bash-stdout>'
_TASK_ID = re.compile(rb"moved to the background \(ID: ([A-Za-z0-9]+)\)")
# path -> (bytes read, ids seen so far)
_seen: dict[str, tuple[int, frozenset[str]]] = {}


def person_task_ids(path: Path) -> frozenset[str]:
    key = str(path)
    try:
        size = path.stat().st_size
    except OSError:
        return frozenset()
    offset, ids = _seen.get(key, (0, frozenset()))
    if size < offset:  # rewritten
        offset, ids = 0, frozenset()
    if offset == size:
        return ids
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read(size - offset)
    except OSError:
        return ids
    end = data.rfind(b"\n") + 1  # a half-written last line waits for next time
    found = {m.decode() for line in data[:end].splitlines() if _LINE in line for m in _TASK_ID.findall(line)}
    ids = ids | found
    if key not in _seen and len(_seen) >= _MAX_ENTRIES:
        _seen.pop(next(iter(_seen)))
    _seen[key] = (offset + end, ids)
    return ids
