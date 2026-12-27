"""The session a piece of work is done for: the agentic process a ``flow`` command names (``X-Flow-Process-Id``), or
the one being launched. ``""`` when nobody's: the app's own screens, a poll."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

_calling: ContextVar[str] = ContextVar("flowpad_calling_process", default="")


def calling_process() -> str:
    """The id of the agentic process the current task works for, or ``""``."""
    return _calling.get()


@contextmanager
def called_by(process_id: Any) -> Iterator[None]:
    """Work inside is done for ``process_id``; nothing changes when it is empty (an enclosing one stays)."""
    if not process_id:
        yield
        return
    token = _calling.set(str(process_id))
    try:
        yield
    finally:
        _calling.reset(token)
