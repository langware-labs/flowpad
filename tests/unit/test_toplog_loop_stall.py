"""The ``loop_stall`` toplog tag names the code that froze the event loop.

A blocking call on the backend loop silences every request and every log line for as
long as it runs (a 16s freeze on prod, 2026-11-03, left nothing in the log). The
watchdog thread sees its stamp go late and logs the loop thread's stack.

No mocks: the loop is really blocked by a synchronous sleep, the real watchdog
thread reports it, read from the real ``toplog`` logger. Only the thresholds are
shortened so the test stays well under a second.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from flow_sdk import toplog
from flow_sdk.server import loop_stall_watchdog as wd

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


@pytest.fixture()
def fast_watchdog(monkeypatch):
    monkeypatch.setattr(wd, "POLL_S", 0.02)
    monkeypatch.setattr(wd, "STALL_S", 0.15)
    monkeypatch.setattr(wd, "_thread", None)


def _blocking_call_on_the_loop() -> None:
    time.sleep(0.4)


async def _stall_once() -> None:
    wd.start()
    await asyncio.sleep(0.1)  # the watcher is stamping
    _blocking_call_on_the_loop()
    await asyncio.sleep(0.15)  # loop is back: the queued stamps run


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "[loop_stall]" in r.getMessage()]


@pytest.mark.asyncio
async def test_a_stall_logs_the_blocking_frame_and_its_length(fast_watchdog, caplog) -> None:
    toplog.enable()
    toplog.on(wd.TAG)
    try:
        with caplog.at_level("INFO", logger="toplog"):
            await _stall_once()
    finally:
        toplog.disable()

    lines = _lines(caplog)
    stalled = [line for line in lines if "loop stalled" in line]
    assert stalled, f"no stall line in {lines}"
    assert "_blocking_call_on_the_loop" in stalled[0]
    assert any("loop resumed after" in line for line in lines)


@pytest.mark.asyncio
async def test_a_stall_is_a_warning_in_the_server_log_when_the_tag_is_off(fast_watchdog, caplog) -> None:
    """A stall nobody was tracing still names its code: the watchdog always watches."""
    toplog.disable()
    with caplog.at_level("WARNING", logger=wd.__name__):
        await _stall_once()

    stalled = [r for r in caplog.records if r.name == wd.__name__ and "loop stalled" in r.getMessage()]
    assert stalled and stalled[0].levelname == "WARNING"
    assert "_blocking_call_on_the_loop" in stalled[0].getMessage()


@pytest.mark.asyncio
async def test_a_gap_the_system_slept_through_is_a_wake_not_a_stall(fast_watchdog, monkeypatch, caplog) -> None:
    """A gap the system slept through logs one INFO wake line, not a stall. Only the slept-time reading is
    raised (a test cannot sleep the machine); the loop is really blocked."""
    asleep = {"extra": 0.0}
    real = wd._slept_total
    monkeypatch.setattr(wd, "_slept_total", lambda: real() + asleep["extra"])

    def _woke() -> bool:
        return any("wake:" in r.getMessage() for r in caplog.records)

    def _sleep_through_the_block() -> None:
        # A real sleep freezes the whole process and the loop runs on resume: block only until the wake is seen.
        asleep["extra"] = 60.0
        deadline = time.monotonic() + 2
        while not _woke() and time.monotonic() < deadline:
            time.sleep(0.005)

    toplog.disable()
    with caplog.at_level("INFO", logger=wd.__name__):
        wd.start()
        await asyncio.sleep(0.1)
        _sleep_through_the_block()
        await asyncio.sleep(0.15)

    lines = [r.getMessage() for r in caplog.records if r.name == wd.__name__]
    assert any("wake: the system slept 60s" in line for line in lines), lines
    assert not any("loop stalled" in line for line in lines), lines


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.sleep_is_not_hang.rules: FAILING? sleep was reported as a hang,
#       or a hang as sleep - read this tag's rules before touching a watchdog
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_on_windows_a_gap_that_stopped_the_watcher_too_is_a_wake_and_a_freeze_after_it_is_a_stall(
    fast_watchdog, monkeypatch, caplog
) -> None:
    """Windows cannot tell slept time; a sleep stops the watcher thread as well. Only its own pause is faked."""
    real_sleep = time.sleep
    pause = {"s": 0.0}

    def _sleep(seconds: float) -> None:
        extra, pause["s"] = (pause["s"], 0.0) if threading.current_thread() is wd._thread else (0.0, pause["s"])
        real_sleep(seconds + extra)

    monkeypatch.setattr(wd.sys, "platform", "win32")
    monkeypatch.setattr(wd.time, "sleep", _sleep)
    toplog.disable()
    with caplog.at_level("INFO", logger=wd.__name__):
        wd.start()
        await asyncio.sleep(0.1)
        pause["s"] = 0.3
        real_sleep(0.3)  # the loop is frozen for the same time
        await asyncio.sleep(0.15)
        slept = [r.getMessage() for r in caplog.records if r.name == wd.__name__]
        _blocking_call_on_the_loop()
        await asyncio.sleep(0.15)

    assert any("wake:" in line for line in slept), slept
    assert not any("loop stalled" in line for line in slept), slept
    assert any("loop stalled" in line for line in _lines(caplog))


def _reading(**spent) -> wd._Reading:
    return wd._Reading(**dict.fromkeys(wd._Reading._fields, 0) | spent)


_MOVING = [((("a.py", "work", line),), True) for line in range(8)]
_ON_ONE_LINE = [((("a.py", "read", 7),), False)] * 8
_STARVED_ON_ONE_LINE = [(stack, True) for stack, _ in _ON_ONE_LINE]
_WAITING_HERE_AND_THERE = [(stack, False) for stack, _ in _MOVING]


@pytest.mark.parametrize(
    ("spent", "held", "looks", "first"),
    [
        ({"loop_cpu": 4.0, "cpu": 4.2}, 0.1, _MOVING, "the loop's own work 4.0s"),
        ({"gc": 4.4, "gc_cpu": 0.9, "gc_full": 1}, 4.4, _ON_ONE_LINE, "garbage collection (1 full, 0.9s CPU) 4.4s"),
        ({"cpu": 0.4, "loop_cpu": 0.2, "no_core": 14.0}, 0.3, _MOVING, "no free core 4.6s"),
        ({"cpu": 0.4, "loop_cpu": 0.4, "no_core": 14.0}, 0.3, _STARVED_ON_ONE_LINE, "no free core 4.6s"),
        ({"cpu": 1.0, "loop_cpu": 1.0, "no_core": 14.0}, 0.1, _WAITING_HERE_AND_THERE, "blocked in a call 3.5s"),
        ({"cpu": 4.8}, 0.1, _MOVING, "other threads' work 4.8s"),
        ({"cpu": 4.8}, 0.1, _ON_ONE_LINE, "blocked in a call 4.5s"),
        ({}, 4.6, _ON_ONE_LINE, "the whole process stood still 4.5s"),
    ],
)
def test_the_resumed_line_names_what_took_the_most_time_first(spent, held, looks, first) -> None:
    assert wd._account(_reading(), _reading(at=5.0, **spent), held, looks).startswith(first)


def test_one_look_elsewhere_does_not_hide_the_place() -> None:
    looks = [((("loop.py", "select", 3),), False), *_MOVING]
    line = wd._account(_reading(), _reading(at=5.0, loop_cpu=4.0, cpu=4.0), 0.1, looks)
    assert line.endswith("in work (a.py:7)")


@pytest.mark.asyncio
async def test_a_collection_that_froze_the_loop_is_named(fast_watchdog, caplog) -> None:
    """The loop's stack shows whatever code was allocating when the collection began."""
    import gc  # not at the top: the capsule above is found by its line

    toplog.disable()

    def slow(phase: str, info: dict) -> None:
        if phase == "start":
            _blocking_call_on_the_loop()

    with caplog.at_level("WARNING", logger=wd.__name__):
        wd.start()
        await asyncio.sleep(0.1)
        gc.callbacks.append(slow)
        gc.collect(0)
        gc.callbacks.remove(slow)
        await asyncio.sleep(0.15)

    resumed = [r.getMessage() for r in caplog.records if "loop resumed after" in r.getMessage()]
    assert resumed and "stall: garbage collection (" in resumed[0], resumed
