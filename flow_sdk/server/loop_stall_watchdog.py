"""Name what froze the backend's event loop (toplog tag ``loop_stall``).

The backend is one asyncio loop: one blocking call freezes every request, and the log
goes silent for the whole stall, so the cause leaves no trace. A
daemon thread asks the loop to stamp the time every ``POLL_S``; when the stamp is more
than ``STALL_S`` late it logs the loop thread's stack - the code holding the loop at
that moment - again every ``REPEAT_S`` while it lasts, and how long it lasted once the
loop is back.

It always watches: with the tag off a stall is a WARNING in the server log (a stall nobody was
tracing is the one that needs a name); with the tag on it goes to toplog as well.
(``flow_sdk/server/run.py`` also has a SIGUSR1 all-thread dump; that one is manual.)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
import traceback

from flow_sdk import toplog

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


_last_stamp = time.monotonic()
_last_slept = _slept_total()
_thread: threading.Thread | None = None


def _stamp() -> None:
    global _last_stamp, _last_slept
    _last_stamp = time.monotonic()
    _last_slept = _slept_total()


def _loop_stack(thread_id: int) -> str:
    frame = sys._current_frames().get(thread_id)
    if frame is None:
        return "<loop thread has no frame>"
    # The whole stack: a ``limit`` keeps the outermost frames and cut the blocking call off.
    return "".join(traceback.format_stack(frame)).rstrip()


def _say(message: str, *args: object, level: int = logging.WARNING) -> None:
    if toplog.is_on(TAG):
        toplog.log(TAG, message, *args)
    else:
        _log.log(level, "[loop_stall] " + message, *args)


def _watch(loop: asyncio.AbstractEventLoop, thread_id: int) -> None:
    stalled_since: float | None = None
    last_dump = 0.0
    while not loop.is_closed():
        before = time.monotonic()
        time.sleep(POLL_S)
        # Windows has no slept-time clock here and its monotonic clock runs through sleep, but a sleep stops this
        # thread too. A call that holds the GIL does the same, so the line names both.
        paused = time.monotonic() - before - POLL_S
        if sys.platform == "win32" and paused > STALL_S:
            _say("wake: the system slept, or the whole process was held, for %.0fs", paused, level=logging.INFO)
            _stamp()
            stalled_since = None
            continue
        try:
            loop.call_soon_threadsafe(_stamp)
        except RuntimeError:  # the loop closed between the check and the call
            return
        now = time.monotonic()
        lag = now - _last_stamp
        slept = _slept_total() - _last_slept
        if lag > STALL_S and slept > SLEPT_S:
            # The machine slept, not the app: say so once and measure again from the wake.
            _say("wake: the system slept %.0fs; loop resumed %.1fs later", slept, lag, level=logging.INFO)
            _stamp()
            stalled_since = None
            continue
        if lag > STALL_S:
            if stalled_since is None:
                stalled_since = _last_stamp
            elif now - last_dump < REPEAT_S:
                continue
            last_dump = now
            _say("loop stalled %.1fs, loop thread is in:\n%s", lag, _loop_stack(thread_id))
        elif stalled_since is not None:
            _say("loop resumed after %.1fs stall", _last_stamp - stalled_since)
            stalled_since = None


def start() -> None:
    """Watch the running loop from a daemon thread. Call it on the loop's own thread."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stamp()  # a stamp from before the watch began is not a stall
    _thread = threading.Thread(
        target=_watch,
        args=(asyncio.get_running_loop(), threading.get_ident()),
        name="loop-stall-watchdog",
        daemon=True,
    )
    _thread.start()
