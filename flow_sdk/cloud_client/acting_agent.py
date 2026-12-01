"""Speaking to the hub as an agent this computer runs: the ``Flowpad-Acting-Agent`` header.

A cloud machine signs in as its agent's own Identity. This computer is signed in as its person, so a request an agent
of theirs makes here names the agent, and the hub treats it as that agent's (it checks the person administers it). The
name rides the task: everything awaited inside :func:`acting_as` -- ``HubProxy`` is the one path out -- carries it.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

HEADER = "Flowpad-Acting-Agent"

_acting: ContextVar[str] = ContextVar("flowpad_acting_agent", default="")


def acting_agent() -> str:
    """The id of the agent the current task speaks as, or ``""``."""
    return _acting.get()


@contextmanager
def acting_as(agent_id: str) -> Iterator[None]:
    """Hub requests inside are the agent's. ``""`` changes nothing (an enclosing name stays)."""
    if not agent_id:
        yield
        return
    token = _acting.set(agent_id)
    try:
        yield
    finally:
        _acting.reset(token)
