"""Focused unit tests for the PTY load-stress fixes (bucket #37).

Covers:
- ``_terminate_pty`` joins the reader thread and calls ``process.close()``
  off-loop so GC never triggers ``PtyProcess.__del__`` on the asyncio loop.
- ``_OutputFeed.next`` coalesces queued chunks while preserving close sentinels.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

pytestmark = pytest.mark.timeout(5)


async def test_terminate_pty_joins_read_thread_and_closes_process():
    from flow_sdk.compute.providers.desktop.provider import _terminate_pty

    events: list[str] = []

    class FakePtyProcess:
        def isalive(self) -> bool:
            return True

        def terminate(self, force: bool = False) -> None:
            events.append(f"terminate:force={force}")

        def close(self) -> None:
            events.append("close")

    def _reader() -> None:
        time.sleep(0.02)
        events.append("thread_done")

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    await _terminate_pty(FakePtyProcess(), read_thread=t)

    assert events[0] == "terminate:force=True"
    assert "thread_done" in events
    assert events[-1] == "close"
    assert not t.is_alive()


async def test_output_feed_coalesces_queued_chunks_and_preserves_close():
    from flow_sdk.builtin.shell import _OutputFeed

    q: asyncio.Queue = asyncio.Queue()
    feed = _OutputFeed(initial=b"", queue=q, snapshot_max_seq=0)
    q.put_nowait((1, b"hello "))
    q.put_nowait((2, b"world"))
    q.put_nowait((3, b"!"))
    q.put_nowait(None)

    first = await feed.next(timeout=1.0)
    assert first == b"hello world!"
    assert feed.closed is False  # readers drop what comes with a closed feed
    second = await feed.next(timeout=1.0)
    assert second == b""
    assert feed.closed is True
