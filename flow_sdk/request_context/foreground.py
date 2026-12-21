"""Cooperative foreground-request priority for background tasks.

Background startup work (e.g. ``index_system_content``) shares the single
asyncio event loop, Python GIL, and SQLite database with user HTTP requests.
While any foreground HTTP request is computing its response (from request
arrival until ``http.response.start``), background loops that call
:func:`yield_to_foreground` park on an ``asyncio.Event`` — no sleep, no timer,
no polling — and resume immediately when the last active foreground request
starts sending its response.

Deadlock freedom:
- Each foreground HTTP request sets a per-task ``ContextVar`` so work running
  *inside* an HTTP request (e.g. an explicit ``POST .../fs-records/index``)
  never treats itself as background and never waits on itself.
- Streaming / SSE responses release their foreground slot on
  ``http.response.start``, so long-lived streams never stall background work.
- A foreground request that waits on a single-flight lock held by background
  work (e.g. ``ComputeNode._index_activity`` with ``queue=True``) wraps that
  wait in :func:`suspend_foreground_priority` so the holder finishes at full
  speed instead of waiting on the queued requester.
"""

from __future__ import annotations

import asyncio
from collections import deque
import weakref
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class _LoopState:
    __slots__ = ("active", "idle")

    def __init__(self) -> None:
        self.active = 0
        self.idle = asyncio.Event()
        self.idle.set()

    def inc(self) -> None:
        self.active += 1
        if self.active == 1:
            self.idle.clear()

    def dec(self) -> None:
        if self.active > 0:
            self.active -= 1
            if self.active == 0:
                self.idle.set()


class _ForegroundSlot:
    """One foreground request's claim on ``_LoopState.active``."""

    __slots__ = ("_state", "_held", "_released")

    def __init__(self, state: _LoopState) -> None:
        self._state = state
        self._held = False
        self._released = False
        self._acquire()

    def _acquire(self) -> None:
        if not self._held and not self._released:
            self._held = True
            self._state.inc()

    def _drop(self) -> None:
        if self._held:
            self._held = False
            self._state.dec()

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._drop()

    def suspend(self) -> bool:
        if self._held:
            self._drop()
            return True
        return False

    def resume(self) -> None:
        self._acquire()


_STATES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopState] = weakref.WeakKeyDictionary()
_CURRENT_SLOT: ContextVar[_ForegroundSlot | None] = ContextVar("_foreground_slot", default=None)
_READ_CACHE: ContextVar[dict | None] = ContextVar("_foreground_read_cache", default=None)


def _is_active_foreground() -> bool:
    """True only while this task belongs to a foreground request STILL holding its slot.

    Detached tasks created via ``asyncio.create_task`` inside an HTTP handler inherit
    the handler's ``_CURRENT_SLOT`` value; checking ``slot._held`` ensures that once
    the spawning request starts sending its response (calling ``slot.release()``),
    every background task it spawned immediately yields to future foreground requests.
    """
    slot = _CURRENT_SLOT.get()
    return slot is not None and slot._held


def is_foreground_request() -> bool:
    """True when the current task is serving an active foreground HTTP request."""
    return _is_active_foreground()


def mark_background_task() -> None:
    """Detach the current task from any inherited foreground request slot."""
    _CURRENT_SLOT.set(None)


def get_scoped_read_cache() -> dict | None:
    """Return the active request-local read cache, or None outside ``scoped_read_cache``."""
    return _READ_CACHE.get()


def clear_scoped_read_cache() -> None:
    """Drop all entries in the active request-local read cache (e.g. after a refresh)."""
    cache = _READ_CACHE.get()
    if cache is not None:
        cache.clear()


@contextmanager
def scoped_read_cache() -> Iterator[dict]:
    """Enable a per-call read-deduplication dict, discarded unconditionally on exit."""
    cache: dict = {}
    token = _READ_CACHE.set(cache)
    try:
        yield cache
    finally:
        _READ_CACHE.reset(token)


def _loop_state() -> _LoopState | None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    state = _STATES.get(loop)
    if state is None:
        state = _LoopState()
        _STATES[loop] = state
    return state


def should_yield_to_foreground() -> bool:
    """True when the caller is background work and a foreground HTTP request is active."""
    if _is_active_foreground():
        return False
    state = _loop_state()
    return state is not None and state.active > 0


async def yield_to_foreground() -> None:
    """Park a background task until no foreground HTTP request is computing.

    No-op when called from inside an active foreground HTTP request or when no
    foreground request is active. Event-driven: wakes immediately on
    ``http.response.start`` of the last active foreground request.
    """
    if _is_active_foreground():
        return
    state = _loop_state()
    if state is not None and state.active > 0:
        await state.idle.wait()


@contextmanager
def foreground_request() -> Iterator[_ForegroundSlot | None]:
    """Mark the current task as an active foreground request until released or exited."""
    state = _loop_state()
    if state is None:
        yield None
        return
    slot = _ForegroundSlot(state)
    token = _CURRENT_SLOT.set(slot)
    try:
        yield slot
    finally:
        slot.release()
        _CURRENT_SLOT.reset(token)


@contextmanager
def suspend_foreground_priority() -> Iterator[None]:
    """Temporarily drop this request's foreground claim while waiting on background work."""
    slot = _CURRENT_SLOT.get()
    if slot is None:
        yield
        return
    suspended = slot.suspend()
    try:
        yield
    finally:
        if suspended:
            slot.resume()


class PriorityAsyncLock:
    """Non-reentrant asyncio lock that wakes foreground waiters before background ones.

    Used to serialize in-process SQLite writer sessions so concurrent writers
    never collide on SQLite's C-level ``BEGIN IMMEDIATE`` busy-handler sleep
    ladder (1→2→5→10→25→50→100ms), and so foreground HTTP requests jump ahead
    of queued background writers as soon as the single active write commits.
    """

    __slots__ = ("_locked", "_high", "_low")

    def __init__(self) -> None:
        self._locked = False
        self._high: deque[asyncio.Future[None]] = deque()
        self._low: deque[asyncio.Future[None]] = deque()

    async def acquire(self, *, high_priority: bool) -> None:
        if not self._locked:
            self._locked = True
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        queue = self._high if high_priority else self._low
        queue.append(fut)
        try:
            await fut
        except BaseException:
            if not fut.done():
                fut.cancel()
            elif not fut.cancelled():
                self.release()
            raise

    def release(self) -> None:
        for queue in (self._high, self._low):
            while queue:
                fut = queue.popleft()
                if not fut.done():
                    fut.set_result(None)
                    return
        self._locked = False

    async def __aenter__(self) -> None:
        await self.acquire(high_priority=_is_active_foreground())

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.release()


class ForegroundPriorityMiddleware:
    """ASGI middleware tracking in-flight HTTP request computation (up to ``http.response.start``)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        use_read_cache = scope.get("path", "").endswith("/createProcess") and scope.get("method") == "POST"
        with foreground_request() as slot:
            cm = scoped_read_cache() if use_read_cache else None
            if cm is not None:
                cm.__enter__()
            try:
                is_streaming = False

                async def priority_send(message: Message) -> None:
                    nonlocal is_streaming
                    mtype = message["type"]
                    if mtype == "http.response.start":
                        headers = message.get("headers") or ()
                        for k, v in headers:
                            if k.lower() == b"content-type" and b"text/event-stream" in v.lower():
                                is_streaming = True
                                break
                        if is_streaming and slot is not None:
                            slot.release()
                    elif mtype == "http.response.body" and not message.get("more_body", False):
                        await send(message)
                        if slot is not None:
                            slot.release()
                        return
                    await send(message)

                await self.app(scope, receive, priority_send)
            finally:
                if cm is not None:
                    cm.__exit__(None, None, None)
