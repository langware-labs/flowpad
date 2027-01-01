"""The ``agent`` source's case in the data source matrix, and the ``Double`` the channel suite drives: a
harness worker over a mailbox you can write into. The matrix case's worker has an empty batch, so a sync
writes none there; a send is the worker's."""
from __future__ import annotations

import json
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pytest

from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.sources.credentials import ResolvedSecrets

from .test_agent_source import AgentSource, _Worker


class Double:
    """agent as a test double: the worker a fetch and a send are handed to (``WorkerTransport``), reading
    a mailbox ``deliver`` writes into. A run answers what a real one leaves behind — a receipt and a batch
    file, read back the way the harness worker reads them — and takes the messages it was told to: the
    newest ``limit``, or on a ``forward`` run the ``limit`` right after ``since``."""

    provider = "agent"
    #: The stranger who writes in: a mail address.
    sender = "alice@example.com"

    def __init__(self, *, connector: str = "gmail"):
        self.config: dict = {"connector": connector, "harness": "claude"}
        self.fields: dict = {}
        self.mailbox: list[dict] = []  # batch rows, oldest first
        self.fetches: list[dict] = []
        self._sent: list[dict] = []
        self._failures: list[int] = []
        self._clock = datetime.now(timezone.utc)
        self._patch = pytest.MonkeyPatch()
        self._folder: Optional[tempfile.TemporaryDirectory] = None

    def __enter__(self) -> "Double":
        self._folder = tempfile.TemporaryDirectory()
        self._patch.setattr(AgentSource, "build", classmethod(lambda cls, binding: cls(binding, worker=self)))
        return self

    def __exit__(self, *exc) -> None:
        self._patch.undo()
        folder, self._folder = self._folder, None
        if folder is not None:
            folder.cleanup()

    async def credentials(self, _row) -> ResolvedSecrets:
        """The harness session holds the connector's sign-in: a source here reads with none."""
        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """A message from ``sender`` in the mailbox now, later than any before it; ``thread`` puts it in
        that thread, else it opens its own."""
        self._clock = max(datetime.now(timezone.utc), self._clock + timedelta(microseconds=1))
        external_id = f"m-{len(self.mailbox) + 1}"
        row = {
            "provider": self.config["connector"], "kind": "content.message.email", "external_id": external_id,
            "name": "", "body": text, "occurred_at": self._clock.isoformat(), "author_display": sender,
            "author_external_id": sender, "thread_key": thread or f"t-{external_id}",
        }
        self.mailbox.append(row)
        return {"external_id": external_id, "thread": row["thread_key"]}

    def fail_next(self, status: int) -> None:
        """The connector answers the worker's next read with ``status``: the run's receipt reports it."""
        self._failures.append(status)

    def sent(self) -> list[dict]:
        return list(self._sent)

    # ── the worker ──────────────────────────────────────────────────────────
    async def fetch(self, *, source_id: str, since: str, limit: int, forward: bool = False, **run) -> dict:
        self.fetches.append({"source_id": source_id, "since": since, "limit": limit, "forward": forward, **run})
        if self._failures:
            return {"error": f"the connector answered {self._failures.pop(0)}"}
        floor = datetime.fromisoformat(since) if since else None
        newer = [r for r in self.mailbox if floor is None or datetime.fromisoformat(r["occurred_at"]) > floor]
        taken = newer[:limit] if forward else newer[-limit:]
        batch = Path(self._folder.name) / "batch.json"
        batch.write_text(json.dumps(taken), encoding="utf-8")
        items = await asset_module("agent", "transport").read_batch(batch, source_id)
        return {"high_water": max((r["occurred_at"] for r in taken), default=""), "items": items}

    async def send(self, *, to: str, text: str, thread_key: str = "", **run) -> dict:
        self._sent.append({"to": to, "text": text, "thread_key": thread_key, **run})
        return {"external_id": f"s-{len(self._sent)}", "drafted": False, "item": None}


@contextmanager
def case(monkeypatch, tmp_path):
    fake = _Worker()
    monkeypatch.setattr(AgentSource, "build", classmethod(lambda cls, binding: cls(binding, worker=fake)))
    yield {
        "config": {"connector": "gmail", "harness": "claude"},
        "min_items": 0,
        "send": {"to": "someone@example.com", "text": "matrix send", "thread_key": "t-1"},
    }
