"""One walk of a folder tree, shared by every lookup of a pass.

A session that has no transcript is searched for in its whole store. A pass over many sessions
would walk that store once for each of them. Inside ``shared_walks()`` the first lookup that needs
the walk makes it and the others read it; outside, each lookup walks for itself.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Hashable, Iterable, Iterator, TypeVar

T = TypeVar("T")

# Held by the thread, not by a ContextVar: a task started from the pass inherits its context and
# would go on reading a walk that is over.
_pass = threading.local()


@contextmanager
def shared_walks() -> Iterator[None]:
    """A pass over many files in one worker-thread job: each tree is walked once until the block ends."""
    _pass.walks = {}
    try:
        yield
    finally:
        _pass.walks = None


def shared_walk(tree: Hashable, walk: Callable[[], Iterable[T]]) -> Iterable[T]:
    """``walk()``; inside a pass, what its first walk of *tree* found."""
    walks = getattr(_pass, "walks", None)
    if walks is None:
        return walk()
    if tree not in walks:
        walks[tree] = list(walk())
    return walks[tree]
