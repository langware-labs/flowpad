"""``Parser`` Protocol — what every per-worker parser implements.

Stateful by design: a parser instance is owned by one ``AgentTranscriptFile``
parse and may cache cross-line state (e.g. codex caches ``thread_id`` from
``thread.started`` to populate ``session_id`` on subsequent lines).
"""

from __future__ import annotations

from typing import Protocol

from ..entry import TranscriptEntry


class Parser(Protocol):
    worker_type: str
    session_id: str  # populated lazily by lines that carry it; "" until then
    # When True the source is a single JSON document (not JSONL): the owning
    # ``AgentTranscriptFile`` reads the whole file and calls ``feed`` once with
    # the parsed object. Defaults False — line-based workers are unaffected.
    whole_document: bool = False
    # Whether a few hundred lines are enough to go on in the middle of a file. False
    # for a parser whose lines can amend what any earlier line said.
    resumable: bool = False
    # Whether the vendor writes its session file anew instead of only adding to it.
    rewrites_file: bool = False

    def feed(self, raw: dict, line_index: int) -> list[TranscriptEntry]:
        """Translate one raw JSONL dict into zero or more entries.

        Most lines yield exactly one entry; codex synthesizes a
        ``ToolUseEntry`` + ``ToolResultEntry`` pair from a single
        ``item.completed:command_execution`` line. Unrecognized lines yield
        a single ``UnknownEntry`` (which warns on construction).
        """
        ...
