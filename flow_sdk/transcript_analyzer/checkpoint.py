"""``TranscriptCheckpoint`` — where a reader of a transcript stood, for a later one to go on from."""

from __future__ import annotations

from flow_sdk.schema.data_spec.spec import DataSpec

from .counters import ProcessCounters


class TranscriptCheckpoint(DataSpec):
    """A position in a transcript file, and what the file says up to there.

    ``AgentTranscriptFile(resume=...)`` reads the landmarks and what follows ``start``, a few
    hundred lines before ``offset``. ``crc`` continues ``start_crc`` over the lines between the
    two: they tell whether this is still the file the checkpoint was taken from.
    """

    offset: int = 0
    crc: int = 0
    start: int = 0
    start_line: int = 0
    start_crc: int = 0
    session_id: str = ""
    #: How many entries the file holds up to ``offset``, and what they add up to.
    entries: int = 0
    counters: ProcessCounters = ProcessCounters()
    #: Where the last prompt, todo list, plan and announced plan file stand: byte offset, line counter.
    landmarks: dict[str, tuple[int, int]] = {}
