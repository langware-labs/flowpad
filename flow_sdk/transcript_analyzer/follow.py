"""``FollowedTranscript``: the entries of a session's transcript, for a stream that follows a turn in it."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from .formats import TranscriptFormat
from .transcript import AgentTranscriptFile

logger = logging.getLogger(__name__)


class FollowedTranscript:
    """Reads a transcript over and over while a turn writes to it, off the event loop.

    A long session's file is tens of megabytes and every step of the turn adds to it, so after the first
    read only what was added is parsed. A file the vendor rewrites (copilot) and a ``derived`` one, which
    the driver rebuilds, are read whole each time they changed: a kept position would silently drop the turn.
    """

    def __init__(self, worker_type: str, session_id: str = "") -> None:
        self._worker_type = worker_type
        self._session_id = session_id
        self._held: AgentTranscriptFile | None = None
        self._held_as: tuple = ()

    async def entries(self, path: Path, form: TranscriptFormat | str | None, *, derived: bool = False) -> list:
        """Every entry of *path* as it stands now. Empty when it cannot be read. One call at a time."""
        return await asyncio.to_thread(self._read, path, form, derived)

    def _read(self, path: Path, form: TranscriptFormat | str | None, derived: bool) -> list:
        try:
            st = path.stat()
            growing = (path, form, st.st_ino)
            unchanged = (*growing, st.st_size, st.st_mtime_ns)
            if self._held is None or self._held_as not in (growing, unchanged):
                self._held = AgentTranscriptFile(
                    self._worker_type, path, session_id=self._session_id, transcript_format=form
                )
                self._held_as = unchanged if derived or self._held.rewritten else growing
            elif self._held_as == growing:
                self._held.parse_delta()
            return list(self._held.entries)
        except Exception:
            logger.exception("follow: transcript parse failed for %s", path)
            self._held = None
            return []
