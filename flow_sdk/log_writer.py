"""Log output that never blocks the thread that logs.

A write to a log file can block: a stalled disk holds every writer on the volume for seconds, a paused
terminal or a full pipe for as long as it likes. Most lines are logged on the event loop, which then
serves nobody. A ``QueuedStream`` only appends to a queue; a thread writes the queue out, in order.

While a write is blocked, up to ``MAX_WAITING`` characters wait. What comes after that is dropped, and a
line in the log says how much. A write slower than ``SLOW_WRITE_S`` gets a line too: the disk stood
still, and nothing else shows it.

An address in a log keeps its place but not its access key (``mask_keys``): whoever holds a page's state key or
the gate token can use this machine, and a log is copied, attached and read by agents.

Standard library only: ``server/run.py`` installs this before anything else on the boot path.
"""

from __future__ import annotations

import atexit
import os
import re
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime
from itertools import groupby
from typing import IO, Any

MAX_WAITING = 4 * 1024 * 1024
#: What a waiting write costs besides its text, so that a flood of tiny ones is bounded too.
WRITE_COST = 100
SLOW_WRITE_S = 1.0
#: The access keys an address can carry: a page's state key under its two names, and the cookie gate's token.
_KEY_IN_ADDRESS = re.compile(r"((?:[?&]|%3F|%26)(?:state|stateKey|cookie-gate)(?:=|%3D))[A-Za-z0-9_-]{16,}", re.I)


def mask_keys(text: str) -> str:
    """``text`` with the value of every access key in an address replaced."""
    return _KEY_IN_ADDRESS.sub(r"\1[key]", text)


class QueuedStream:
    """A text stream whose ``write`` returns at once. Everything else is the wrapped stream's own."""

    def __init__(self, writer: LogWriter, stream: IO[str]) -> None:
        self._writer = writer
        self._stream = stream

    def write(self, text: str) -> int:
        if not isinstance(text, str):  # click writes b"" to find out whether a stream is binary
            raise TypeError(f"write() argument must be str, not {type(text).__name__}")
        self._writer.put(self._stream, text)
        return len(text)

    def flush(self) -> None:
        """Does not wait: every logging handler flushes after each line. ``finish`` waits."""

    def close(self) -> None:
        self._writer.finish()  # ``logging`` closes its files at exit, whatever still waits for them
        self._stream.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class LogWriter:
    """One queue and its thread. Streams that share a writer keep their common order (stdout and stderr);
    another file gets its own writer, so that the thread can join what waits into one write."""

    def __init__(self, max_waiting: int = MAX_WAITING) -> None:
        self._max_waiting = max_waiting
        self._reset(direct=False)
        _writers.append(self)
        threading.Thread(target=self._run, name="log-writer", daemon=True).start()

    def _reset(self, *, direct: bool) -> None:
        # Its lock is an RLock: a signal handler or a finalizer may log while its own thread is in here.
        self._changed = threading.Condition()
        self._queue: deque[tuple[IO[str], str]] = deque()
        self._accepted = self._written = 0  # characters, WRITE_COST included
        self._dropped: Counter[IO[str]] = Counter()
        self._direct = direct

    def wrap(self, stream: IO[str]) -> QueuedStream:
        return QueuedStream(self, stream)

    def put(self, stream: IO[str], text: str) -> None:
        with self._changed:
            if not self._direct:
                if self._accepted - self._written < self._max_waiting:
                    self._queue.append((stream, text))
                    self._accepted += len(text) + WRITE_COST
                else:
                    if stream not in self._dropped:
                        self._accepted += WRITE_COST  # the line that will say so
                    self._dropped[stream] += 1
                self._changed.notify_all()
                return
        _write(stream, text)

    def finish(self) -> None:
        with self._changed:
            upto = self._accepted
            self._changed.notify_all()  # a signal may have stopped its own thread's ``put`` before this
            self._changed.wait_for(lambda: self._written >= upto)
            self._direct = True

    def _run(self) -> None:
        lost: Counter[IO[str]] = Counter()
        written = 0
        while True:
            with self._changed:
                self._written += written
                self._changed.notify_all()
                self._changed.wait_for(lambda: self._queue or self._dropped)
                batch, self._queue = self._queue, deque()
                dropped, self._dropped = self._dropped, Counter()  # all of it came after this batch
            lost = _name_lost(lost)
            for stream, writes in groupby(batch, key=lambda write: write[0]):
                texts = [text for _, text in writes]
                began = time.monotonic()
                if not _write(stream, "".join(texts)):
                    lost[stream] += len(texts)
                elif (took := time.monotonic() - began) > SLOW_WRITE_S:
                    _write(stream, _notice(f"the write above took {took:.1f}s"))
            lost += _name_lost(dropped)
            written = sum(len(text) + WRITE_COST for _, text in batch) + WRITE_COST * len(dropped)


def _write(stream: IO[str], text: str) -> bool:
    text = mask_keys(text)  # here, on the writer's thread: never on the one that logs
    try:
        try:
            stream.write(text)
        except UnicodeEncodeError:  # one odd file name must not cost the lines joined with it
            stream.write(text.encode(stream.encoding, "backslashreplace").decode(stream.encoding))
        stream.flush()
        return True
    except Exception:  # noqa: BLE001 - disk full, terminal gone: the thread outlives it, and the loss is counted
        return False


def _name_lost(lost: Counter[IO[str]]) -> Counter[IO[str]]:
    """Say in each stream how much of it is missing; return what could not be said yet."""
    return Counter({s: n for s, n in lost.items() if not _write(s, _notice(f"writes lost here: {n}"))})


def _notice(what: str) -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S,%f}"[:-3] + f" WARNING:{__name__}:[log] {what}\n"


_writers: list[LogWriter] = []


def finish() -> None:
    """Wait until everything logged so far is written; from then on a write goes straight to its stream.

    ``atexit`` does it. A process that ends without that, by a signal or ``os._exit``, calls it itself."""
    for writer in _writers:
        writer.finish()


atexit.register(finish)
if hasattr(os, "register_at_fork"):  # a forked child has the queues but not the threads
    os.register_at_fork(after_in_child=lambda: [writer._reset(direct=True) for writer in _writers])


def install() -> None:
    """Send this process's stdout and stderr through a writer: logging, uvicorn, warnings and ``print``."""
    writer = LogWriter()
    for name in ("stdout", "stderr"):
        if (stream := getattr(sys, name)) is not None:  # Windows without a console
            setattr(sys, name, writer.wrap(stream))
