"""Name what froze the backend's event loop (toplog tag ``loop_stall``).

The backend is one asyncio loop: one blocking call freezes every request, and the log
goes silent for the whole stall, so the cause leaves no trace. A
daemon thread asks the loop to stamp the time every ``POLL_S``; when the stamp is more
than ``STALL_S`` late it logs the loop thread's stack - the code holding the loop at
that moment - again every ``REPEAT_S`` while it lasts. Once the loop is back it logs how
long it lasted and where that time went, the largest part first (``_account``): the same
stack stands there for slow code, a garbage collection, a busy machine and a blocked file.

It always watches: with the tag off a stall is a WARNING in the server log (a stall nobody was
tracing is the one that needs a name); with the tag on it goes to toplog as well.
(``flow_sdk/server/run.py`` also has a SIGUSR1 all-thread dump; that one is manual.)
"""

from __future__ import annotations

import asyncio
import ctypes
import gc
import logging
import os
import sys
import threading
import time
import traceback
from collections import Counter
from types import FrameType
from typing import NamedTuple

from flow_sdk import toplog

try:
    import resource
except ImportError:  # Windows
    resource = None

_log = logging.getLogger(__name__)

TAG = "loop_stall"
POLL_S = 0.5
STALL_S = 2.0
REPEAT_S = 5.0
#: System sleep inside a gap, past which the gap is a wake (the machine slept), not a frozen loop.
SLEPT_S = 1.0

# A clock that keeps counting while the system sleeps; ``time.monotonic`` does not (macOS: mach_absolute_time
# = CLOCK_UPTIME_RAW; Linux: CLOCK_MONOTONIC). Their difference is the time slept since boot.
_SLEEP_CLOCK = getattr(time, "CLOCK_BOOTTIME", None) or (time.CLOCK_MONOTONIC if sys.platform == "darwin" else None)


def _slept_total() -> float:
    """Seconds the system has slept since boot; 0 where the platform cannot tell (Windows: see ``_watch``)."""
    return time.clock_gettime(_SLEEP_CLOCK) - time.monotonic() if _SLEEP_CLOCK is not None else 0.0


if sys.platform == "darwin":
    _libc = ctypes.CDLL(None)
    _tick = (ctypes.c_uint32 * 2)()
    _libc.mach_timebase_info(_tick)


class _RusageV4(ctypes.Structure):  # <sys/resource.h>: v[0], v[1] user and system time, v[34] running or ready to run
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("v", ctypes.c_uint64 * 64)]


def _no_core_total() -> float | None:
    """Seconds this process's threads were ready to run and no core was free, summed; None where unknown (not macOS)."""
    usage = _RusageV4()
    if sys.platform != "darwin" or _libc.proc_pid_rusage(os.getpid(), 4, ctypes.byref(usage)):
        return None
    return (usage.v[34] - usage.v[0] - usage.v[1]) * _tick[0] / _tick[1] / 1e9


_loop_port = 0  # the loop's thread, for the kernel (macOS)


def _wants_a_core() -> bool:
    """Whether the loop's thread runs or could run now (macOS). A thread that waits for the interpreter lock counts
    too: this call lets go of it."""
    info, size = (ctypes.c_int32 * 10)(), ctypes.c_uint32(10)  # THREAD_BASIC_INFO of <mach/thread_info.h>
    return sys.platform == "darwin" and not _libc.thread_info(_loop_port, 3, info, ctypes.byref(size)) and info[6] == 1


class _Gc:
    """Time inside garbage collections. One runs in whichever thread allocates, and no other thread runs meanwhile."""

    began: tuple[float, float, float] | None = None
    wall = cpu = loop_cpu = 0.0
    full = 0


_loop_thread = 0


def _on_gc(phase: str, info: dict) -> None:
    now = time.monotonic(), time.thread_time(), time.process_time()
    if phase == "start":
        _Gc.began = now
        _Gc.full += info["generation"] == 2
    elif _Gc.began is not None:
        cpu = now[1] - _Gc.began[1]
        _Gc.wall += now[0] - _Gc.began[0]
        _Gc.cpu += cpu
        _Gc.loop_cpu += cpu if threading.get_ident() == _loop_thread else 0.0
        _Gc.began = None


class _Reading(NamedTuple):
    """Counters that only grow: two readings say where the time between them went."""

    at: float
    slept: float
    loop_cpu: float  # of the loop's thread, without collections
    cpu: float  # of all threads, without collections
    gc: float
    gc_cpu: float
    gc_full: int
    no_core: float | None
    faults: int  # memory pages fetched: from the compressor, from swap or from a file


def _read() -> _Reading:
    """Only on the loop's thread: ``thread_time`` is the caller's."""
    usage = resource.getrusage(resource.RUSAGE_SELF) if resource else None
    at, cpu = time.monotonic(), time.process_time()
    # Another thread's collection lets this one run before its last callback has counted it.
    began, _, cpu_began = _Gc.began or (at, 0.0, cpu)
    gc_cpu = _Gc.cpu + cpu - cpu_began
    return _Reading(
        at,
        _slept_total(),
        time.thread_time() - _Gc.loop_cpu,
        cpu - gc_cpu,
        _Gc.wall + at - began,
        gc_cpu,
        _Gc.full,
        _no_core_total(),
        usage.ru_minflt + usage.ru_majflt if usage else 0,
    )


_last = _read()
_thread: threading.Thread | None = None


def _stamp() -> None:
    global _last
    _last = _read()


def _restart() -> None:
    """Measure again from now (the machine woke). Runs on the watcher, so the counters stay the loop's own."""
    global _last
    _last = _last._replace(at=time.monotonic(), slept=_slept_total())


def _loop_stack(thread_id: int) -> str:
    frame = sys._current_frames().get(thread_id)
    if frame is None:
        return "<loop thread has no frame>"
    # The whole stack: a ``limit`` keeps the outermost frames and cut the blocking call off.
    return "".join(traceback.format_stack(frame)).rstrip()


def _look(frame: FrameType | None) -> tuple:
    """``(file, function, line)`` of a frame and its callers, the outermost first. Without a collection's
    callbacks: they run in the middle of whatever code allocated."""
    if frame is None:
        return ()
    callbacks = [getattr(callback, "__code__", None) for callback in gc.callbacks]
    frames = [(f.f_code, line) for f, line in traceback.walk_stack(frame) if f.f_code not in callbacks]
    return tuple((code.co_filename, code.co_name, line) for code, line in reversed(frames))


def _innermost(frames) -> str:
    return " < ".join(f"{name} ({os.path.basename(file)}:{line})" for file, name, line in list(frames)[-3:][::-1])


def _other_threads(loop_thread: int) -> str:
    """Where the other threads are, threads in the same place counted together, the odd one out first."""
    ours = {loop_thread, threading.get_ident()}
    places = Counter(_innermost(_look(frame)) for ident, frame in sys._current_frames().items() if ident not in ours)
    return "; ".join(f"{n}x {place}" for place, n in sorted(places.items(), key=lambda p: p[1])[:8])


def _where(looks: list[tuple]) -> tuple:
    """The innermost place more than half of the looks share: one look elsewhere does not hide it."""
    depth, there = 0, looks
    while deeper := Counter(look[depth][:2] for look in there if len(look) > depth).most_common(1):
        step, n = deeper[0]
        if 2 * n <= len(looks):
            break
        there = [look for look in there if len(look) > depth and look[depth][:2] == step]
        depth += 1
    return there[-1][:depth] if depth else ()


def _account(a: _Reading, b: _Reading, held: float, looks: list[tuple[tuple, bool]]) -> str:
    """Where the time from ``a`` to ``b`` went, the largest part first.

    ``held`` is the longest the watcher itself could not run: one call, or a collection, kept the interpreter
    lock. ``looks`` are the loop thread's stacks during the stall, each with whether it wanted a core."""
    wall, loop, collected = b.at - a.at, b.loop_cpu - a.loop_cpu, b.gc - a.gc
    others = max(0.0, b.cpu - a.cpu - loop)
    rest = max(0.0, wall - collected - loop)
    known = a.no_core is not None and b.no_core is not None
    stacks = [stack for stack, _ in looks]
    wanted = sum(wants for _, wants in looks) / len(looks) if looks else 1.0
    on_one_line = len(looks) > 1 and len(set(stacks)) == 1
    # No CPU used or wanted, on one line at every look, the watcher on time: that call blocks, whatever runs beside it.
    blocked = on_one_line and wanted <= 0.25 and held < wall / 4 and collected + loop < wall / 10
    in_the_way = min(rest, others) if not blocked else 0.0
    # Summed over threads, so it can only explain what is left of the time in which the loop wanted to run.
    ready = held + (wall - held) * wanted - collected - loop - in_the_way
    no_core = max(0.0, min(ready, rest - in_the_way, b.no_core - a.no_core)) if known and not blocked else 0.0
    still = (
        "the whole process stood still"
        if held > wall / 2
        else "blocked in a call"
        if known
        else "blocked, or no free core"
    )
    parts = {
        f"garbage collection ({b.gc_full - a.gc_full} full, {b.gc_cpu - a.gc_cpu:.1f}s CPU)": collected,
        "the loop's own work": loop,
        "no free core": no_core,
        "other threads' work": in_the_way,
        # The loop was idle for up to one poll between its last stamp and the stall.
        still: rest - no_core - in_the_way - POLL_S,
    }
    said = [f"{name} {s:.1f}s" for name, s in sorted(parts.items(), key=lambda p: -p[1]) if s >= 0.05]
    if held >= wall / 10:
        said.append(f"no other thread could run for {held:.1f}s")
    said.append(f"{others:.1f}s CPU in other threads")
    if resource:
        said.append(f"{b.faults - a.faults} page faults")
    if place := _where(stacks):
        said.append("in " + _innermost(place))
    return ", ".join(said)


def _say(message: str, *args: object, level: int = logging.WARNING) -> None:
    if toplog.is_on(TAG):
        toplog.log(TAG, message, *args)
    else:
        _log.log(level, "[loop_stall] " + message, *args)


def _watch(loop: asyncio.AbstractEventLoop, thread_id: int) -> None:
    since = _last  # the loop's reading before the gap being watched
    last_dump: float | None = None
    held = 0.0
    looks: list[tuple[tuple, bool]] = []
    while not loop.is_closed():
        due = time.monotonic() + POLL_S
        time.sleep(POLL_S)
        # Windows has no slept-time clock here and its monotonic clock runs through sleep, but a sleep stops this
        # thread too. A call that holds the GIL does the same, so the line names both.
        paused = time.monotonic() - due
        if sys.platform == "win32" and paused > STALL_S:
            _say("wake: the system slept, or the whole process was held, for %.0fs", paused, level=logging.INFO)
            _restart()
            since, last_dump, held, looks = _last, None, 0.0, []
            continue
        try:
            loop.call_soon_threadsafe(_stamp)
        except RuntimeError:  # the loop closed between the check and the call
            return
        now, last = time.monotonic(), _last
        lag = now - last.at
        slept = _slept_total() - last.slept
        if lag > STALL_S and slept > SLEPT_S:
            # The machine slept, not the app: say so once and measure again from the wake.
            _say("wake: the system slept %.0fs; loop resumed %.1fs later", slept, lag, level=logging.INFO)
            _restart()
            since, last_dump, held, looks = _last, None, 0.0, []
            continue
        if last is not since:
            # Also a stall that was over before this thread could look: a call that keeps the lock hides it.
            if last.at - since.at > STALL_S:
                account = _account(since, last, max(held, last.at - due), looks)
                _say("loop resumed after %.1fs stall: %s", last.at - since.at, account)
            since, last_dump, held, looks = last, None, 0.0, []
        held = max(held, now - max(due, last.at))
        if lag > 1.5 * POLL_S:
            # Not kept in a name: a frame keeps everything its function held.
            looks.append((_look(sys._current_frames().get(thread_id)), _wants_a_core()))
        if lag > STALL_S and (last_dump is None or now - last_dump >= REPEAT_S):
            last_dump = now
            others = _other_threads(thread_id) or "none"
            _say("loop stalled %.1fs, loop thread is in:\n%s\n  other threads: %s", lag, _loop_stack(thread_id), others)


def start() -> None:
    """Watch the running loop from a daemon thread. Call it on the loop's own thread."""
    global _thread, _loop_thread, _loop_port
    if _thread is not None and _thread.is_alive():
        return
    _loop_thread = threading.get_ident()
    if sys.platform == "darwin":
        _loop_port = _libc.mach_thread_self()
    if _on_gc not in gc.callbacks:
        gc.callbacks.append(_on_gc)
    _stamp()  # a stamp from before the watch began is not a stall
    _thread = threading.Thread(
        target=_watch,
        args=(asyncio.get_running_loop(), _loop_thread),
        name="loop-stall-watchdog",
        daemon=True,
    )
    _thread.start()
