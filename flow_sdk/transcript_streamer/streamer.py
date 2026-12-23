"""TranscriptStreamer — per-session delta streamer over a single transcript JSONL.

Composes ``AgentTranscriptFile`` (which owns the parser + fold logic + offset
state) with an ``asyncio.Lock`` to serialize concurrent change notifications.
Pure orchestration: never touches ``parser.feed``, never iterates lines, never
folds. All parsing lives on ``AgentTranscriptFile.parse_delta``.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from flow_sdk.transcript_analyzer.checkpoint import TranscriptCheckpoint
from flow_sdk.transcript_analyzer.entry import TranscriptEntry
from flow_sdk.transcript_analyzer.transcript import AgentTranscriptFile

T = TypeVar("T")


class TranscriptStreamer:
    """One per session. Holds the per-session ``AgentTranscriptFile`` (which
    carries the delta state) and a lock that serializes concurrent ``notify_change``
    calls. ``last_activity`` is consulted by the registry's idle sweeper.

    With a ``checkpoint`` the file is taken up there: ``transcript`` holds its last
    lines and landmarks, and ``whole()`` is the conversation from its first line.
    """

    def __init__(self, jsonl_path: Path, worker_type: str, checkpoint: TranscriptCheckpoint | None = None) -> None:
        # session_id is resolved by the parser from the file content (see
        # ``self.session_id`` below). The registry keys streamers by path,
        # not session_id, because for some workers (Codex) the file stem
        # is a timestamp+uuid composite — only the parser knows the true id.
        self.transcript = AgentTranscriptFile(
            worker_type=worker_type,
            path=jsonl_path,
            resume=checkpoint,
        )
        self.last_activity: float = time.monotonic()
        self._lock = asyncio.Lock()
        self._whole: AgentTranscriptFile | None = None
        self._whole_lock = asyncio.Lock()
        # Deliveries begun and not finished. One that is cut off is never counted down.
        self.delivering = 0
        # A delivery found no owner: one that comes later needs those entries.
        self.missed = False
        # The cursor row could not follow yet: the owner was at work when it was to be saved.
        self.unsaved = False
        # Set by the owner of the session: True while it still works on entries it was given.
        self.working: Callable[[], bool] = lambda: False

    @property
    def session_id(self) -> str:
        """Parser-resolved session id (from the file's first identifying line).
        May be empty until the first delta has been parsed."""
        return self.transcript.session_id

    @property
    def jsonl_path(self) -> Path:
        return self.transcript.path

    async def notify_change(self) -> list[TranscriptEntry]:
        """Read whatever the file has appended since the previous call and
        return the new entries (typed, folded). Caller (registry) fans out
        to subscribers. Concurrent callers serialize via ``_lock``.

        The parse is synchronous CPU+file I/O (can be a full-history read for
        a fresh streamer) — it runs in a worker thread so a large transcript
        never stalls the event loop. The lock is held across the thread hop,
        keeping the AgentTranscriptFile's delta state single-threaded.
        """
        async with self._lock:
            self.last_activity = time.monotonic()
            return await asyncio.to_thread(self.transcript.parse_delta)

    async def read(self, fn: Callable[[AgentTranscriptFile], T]) -> T:
        """Run ``fn(transcript)`` while no delta is being parsed, and return its result.

        A parse mutates rows the transcript has already published: Claude's
        keep-last usage dedup zeroes an earlier snapshot's rows in place before
        re-emitting them. A reader that sums ``usage`` during a parse can see
        totals dip; under the lock the walk is exact. ``fn`` is synchronous and
        runs on the event loop — keep it to a walk, and never call back into
        this streamer from it (the lock is not re-entrant).
        """
        async with self._lock:
            return fn(self.transcript)

    async def whole(self) -> AgentTranscriptFile:
        """The transcript with its beginning, for a reader of the whole conversation.

        ``transcript`` is that, unless the file was taken up at a checkpoint. Then the file is
        read a second time from its start, once, beside the deliveries and never through them.
        """
        if not self.transcript.before.offset:
            return self.transcript
        async with self._whole_lock:
            if self._whole is None:
                self._whole = await asyncio.to_thread(AgentTranscriptFile, self.transcript.worker_type, self.jsonl_path)
            else:
                await asyncio.to_thread(self._whole.parse_delta)
            return self._whole

    async def checkpoint(self) -> TranscriptCheckpoint | None:
        """Where the delivered entries end; None while any of them is still being worked on."""
        async with self._lock:
            if self.delivering or self.working():
                return None
            return await asyncio.to_thread(self.transcript.checkpoint)

    async def force_reparse(self) -> list[TranscriptEntry]:
        """Reset offset to 0 and re-emit the full file as one delta. Debug knob."""

        def _reparse() -> list[TranscriptEntry]:
            self.transcript.force_reparse()
            return self.transcript.parse_delta()

        async with self._lock:
            self.last_activity = time.monotonic()
            return await asyncio.to_thread(_reparse)
