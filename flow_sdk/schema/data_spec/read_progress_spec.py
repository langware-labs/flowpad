"""``ingest.read_progress`` — one read of one source, as it runs and as it ended.

The engine's value of a read (``flow_sdk/ingest/read_run.py``): what the Stream Inbox's read list and
status block draw, what the ``ingest.<provider>.sync.progress`` tag carries, and what
``data_source/{id}/read_status`` answers. A driver never builds one; it may add to the running one
through ``report_progress``.
"""
from __future__ import annotations

from typing import ClassVar, Optional

from pydantic import Field

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec.spec import DataSpec


class ReadStage(StrEnum):
    #: Waiting for one of the driver's read slots (``limits.concurrent_reads``); the limit has not started.
    QUEUED = "queued"
    #: Opening the source: credentials, the session, who it reads as.
    CONNECTING = "connecting"
    #: Reading pages from the outside system.
    FETCHING = "fetching"
    #: Placing what was read; local, never stopped.
    SAVING = "saving"
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


#: The stages a read ends in.
FINISHED = frozenset({ReadStage.DONE, ReadStage.FAILED, ReadStage.STOPPED})


class StopReason(StrEnum):
    #: The read passed its limit.
    TIMEOUT = "timeout"
    #: A person pressed Stop.
    USER = "user"


class ReadResultSpec(DataSpec):
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0


class ReadProgressSpec(DataSpec):
    spec_kind: ClassVar[str] = "ingest.read_progress"

    source_id: str
    provider: str
    run_id: str
    #: What started it: ``schedule`` | ``attention`` | ``pull`` | ``change`` | ``reply``.
    trigger: str = "schedule"
    stage: ReadStage = ReadStage.CONNECTING
    #: ISO-8601: when the read got its slot and its clock started; None while queued.
    started_at: Optional[str] = None
    #: ISO-8601: when it ended.
    ended_at: Optional[str] = None
    #: Seconds the read may take; None = no limit.
    limit_s: Optional[float] = None
    #: Pages read so far, and how many items they held.
    page: int = Field(default=0, ge=0)
    checked: int = Field(default=0, ge=0)
    #: Reads of this driver running right now, when the driver caps them (shown while queued).
    in_use: int = Field(default=0, ge=0)
    #: The agentic process reading, when a worker reads (``Open worker``).
    worker_id: Optional[str] = None
    #: What it brought, when it ended ``done``.
    result: Optional[ReadResultSpec] = None
    #: Why it stopped (``StopReason``), when it ended ``stopped``.
    reason: Optional[StopReason] = None
    #: The stage it was in when it stopped or failed.
    stopped_in: Optional[ReadStage] = None
    #: The failure's code and sentence, when it ended ``failed`` (the row's ``error_code`` / ``error_detail``).
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    #: Seconds it took, once ended.
    seconds: Optional[float] = None


__all__ = ["FINISHED", "ReadProgressSpec", "ReadResultSpec", "ReadStage", "StopReason"]
