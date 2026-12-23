"""The ``task_manager`` source's case in the data source matrix, and the ``Double`` the channel suite drives.

A sync pulls the principal's tasks: the one task ``prepare`` delegates lists its ledger log (the
``created`` comment), so a sync ingests at least one item. A send is the principal's reply on that
task — the ledger's ``replied`` event. The task's owner is another agent, never a subagent, so no run
is dispatched for it.
"""
from __future__ import annotations

import asyncio
import contextvars
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Optional

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid

PRINCIPAL = f"agent:{mint_uuid()}"


class Double:
    """task_manager as a test double. The provider is the task ledger itself, so nothing is faked but who
    writes: ``deliver`` is another principal's ``replied`` event on a task the channel's principal
    delegated to it, written to the real ledger; ``sent`` is what the principal wrote back, read from it."""

    provider = "task_manager"

    def __init__(self) -> None:
        self.principal = f"agent:{mint_uuid()}"
        #: The stranger who writes in: the agent the principal's tasks are delegated to.
        self.sender = f"agent:{mint_uuid()}"
        self.config: dict = {"principal": self.principal}
        self.fields: dict = {"account_key": self.principal}
        self._tasks: dict[str, str] = {}  # who writes in → the task they write on
        self._failures: list[int] = []
        self._patch = pytest.MonkeyPatch()
        self._blobs: Optional[tempfile.TemporaryDirectory] = None

    def __enter__(self) -> "Double":
        from flow_sdk.builtin.task import Task  # noqa: PLC0415

        read, failures = Task.get_all.__func__, self._failures

        async def get_all(cls, *args: Any, **kwargs: Any):
            if failures:
                raise OSError(f"the task store answered {failures.pop(0)}")
            return await read(cls, *args, **kwargs)

        self._patch.setattr(Task, "get_all", classmethod(get_all))
        # A comment's body is a blob: outside a service it is saved to a folder of the double's own.
        from flow_sdk.config import default_service_config  # noqa: PLC0415
        from flow_sdk.request_context import methods as context  # noqa: PLC0415
        from flow_sdk.storage.local_fs_driver import LocalStorageDriver  # noqa: PLC0415

        self._blobs = tempfile.TemporaryDirectory()
        self._patch.setattr(default_service_config, "development", True)
        self._patch.setattr(context, "test_storage_fallback", LocalStorageDriver(self._blobs.name))
        return self

    def __exit__(self, *exc) -> None:
        self._patch.undo()
        blobs, self._blobs = self._blobs, None
        if blobs is not None:
            blobs.cleanup()

    async def credentials(self, _row):
        """The ledger is this machine's own: a source reads it with no credentials."""
        from flow_sdk.sources.credentials import ResolvedSecrets  # noqa: PLC0415

        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """``sender`` says ``text`` on a task now: ``thread`` (a task id), else the one task the principal
        delegated to them. The task is the thread."""
        return _wait(self._say(text, sender, thread))

    def fail_next(self, status: int) -> None:
        """The task store fails the next read of the principal's tasks, once."""
        self._failures.append(status)

    def sent(self) -> list[dict]:
        """Every comment the principal wrote on the double's tasks, oldest first."""
        return _wait(self._said())

    async def _say(self, text: str, sender: str, thread: Optional[str]) -> dict:
        from flow_sdk.builtin.comment import Comment  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
        from flow_sdk.tasks import ledger  # noqa: PLC0415

        task_id = thread or self._tasks.get(sender)
        if not task_id:
            task = await ledger.create(title="Suite task", brief="Report on me.", creator=self.principal, owner=sender)
            task_id = self._tasks[sender] = task.id
        before = datetime.now(timezone.utc)
        task = await ledger.record(task_id, ledger.TaskEvent.REPLIED, author=sender, text=text)
        match = ExpressionNode(op=QueryOp.AND, operands=[
            ExpressionNode(op=QueryOp.EQ, operands=["parent_type_id", str(task.typeid)]),
            ExpressionNode(op=QueryOp.GE, operands=["created_date", before]),
        ])
        written = sorted(await Comment.get_all(QueryFilter(match=match)) or [], key=lambda c: str(c.created_date or ""))
        return {"external_id": f"{task.id}:{written[-1].id}", "thread": task.id}

    async def _said(self) -> list[dict]:
        from flow_sdk.builtin.task import Task  # noqa: PLC0415
        from flow_sdk.tasks import ledger  # noqa: PLC0415

        out = []
        for task_id in self._tasks.values():
            for comment in await ledger.comments(await Task.get_by_id(task_id)):
                data = comment.data or {}
                if data.get("author") == self.principal and data.get("task_event") != "created":
                    out.append({"text": str(data.get("text") or ""), "thread": task_id, "external_id": f"{task_id}:{comment.id}"})
        return out


def _wait(work) -> Any:
    """``work`` to its end, from code that cannot await it: on the running loop's thread it would never
    run, so it gets a loop of its own on another."""
    done: dict = {}

    def run() -> None:
        try:
            done["value"] = asyncio.run(work)
        except BaseException as exc:  # noqa: BLE001 — handed to the caller
            done["error"] = exc

    # In the caller's context: the request context (whose storage a comment's body is saved to) comes along.
    thread = threading.Thread(target=contextvars.copy_context().run, args=(run,))
    thread.start()
    thread.join()
    if "error" in done:
        raise done["error"]
    return done["value"]


@contextmanager
def case(monkeypatch, tmp_path):
    async def prepare(_source_id: str) -> dict:
        from flow_sdk.tasks import ledger  # noqa: PLC0415

        task = await ledger.create(title="Matrix task", brief="Reply on me.", creator=PRINCIPAL,
                                   owner=f"agent:{mint_uuid()}")
        return {"send": {"to": task.id, "thread_key": task.id, "text": "matrix send"}}

    yield {"config": {"principal": PRINCIPAL}, "min_items": 1, "prepare": prepare,
           "send": {"to": "set by prepare", "text": "matrix send"}}
