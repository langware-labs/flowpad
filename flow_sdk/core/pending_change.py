"""One running change per key — a sign-in that waits for a person, which anyone may join or stop.

    pending = PendingChanges()
    task = pending.begin("gcp", sign_in, done=tell_the_app)   # the one that runs, when one does
    await pending.join(task)                                   # its result; None when it was stopped
    await pending.cancel("gcp")                                # nothing runs for it after this

The change is nobody's request: the window that asked may close, and it goes on. It ends with the app (`stop_all`),
and so does a request that waits for a person itself (`ends_with_app`).
"""
from __future__ import annotations

import asyncio
import logging
import weakref
from contextlib import contextmanager
from typing import Any, Callable, Coroutine, Hashable, Iterator, Optional, TypeVar

from flow_sdk.request_context.detached import add_detached_done_callback, create_detached_task

logger = logging.getLogger(__name__)
_T = TypeVar("_T")
_everywhere: "weakref.WeakSet[PendingChanges]" = weakref.WeakSet()
_requests: "weakref.WeakSet[asyncio.Task[Any]]" = weakref.WeakSet()


class PendingChanges:
    def __init__(self) -> None:
        self._tasks: dict[Hashable, "asyncio.Task[Any]"] = {}
        _everywhere.add(self)

    def running(self, key: Hashable) -> bool:
        return key in self._tasks

    def begin(
        self, key: Hashable, work: Callable[[], Coroutine[Any, Any, _T]], *, done: Callable[[Optional[_T]], None]
    ) -> "asyncio.Task[_T]":
        """Start ``work`` for ``key``, or answer the change that already runs for it. ``done`` hears the result as
        soon as it no longer counts as running, before anyone who joined: None when it was stopped or raised."""
        if (current := self._tasks.get(key)) is not None:
            return current

        def ended(task: "asyncio.Task[_T]") -> None:
            self._tasks.pop(key, None)
            failed = None if task.cancelled() else task.exception()
            if failed is not None:
                logger.warning("a pending change failed: %s", type(failed).__name__)
            done(None if task.cancelled() or failed is not None else task.result())

        task = self._tasks[key] = create_detached_task(work())
        add_detached_done_callback(task, ended)
        return task

    async def join(self, task: "asyncio.Task[_T]") -> Optional[_T]:
        """``task``'s result, None when it was stopped. The caller going away does not stop it."""
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                return None
            raise

    async def cancel(self, key: Hashable) -> None:
        """Stop the change that runs for ``key``, if one does, and wait until it is over."""
        if (task := self._tasks.get(key)) is not None:
            task.cancel()
            await asyncio.wait({task})


@contextmanager
def ends_with_app() -> Iterator[None]:
    """Around what may make this very request wait for a person: :func:`stop_all` stops it too."""
    task = asyncio.current_task()
    outermost = task not in _requests
    _requests.add(task)
    try:
        yield
    finally:
        if outermost:
            _requests.discard(task)


def stop_all() -> None:
    """Stop every running change: the app is closing, and a request that waits for one would hold it open."""
    for pending in list(_everywhere):
        for task in list(pending._tasks.values()):
            task.cancel()
    for task in list(_requests):
        task.cancel()


__all__ = ["PendingChanges", "ends_with_app", "stop_all"]
