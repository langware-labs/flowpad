"""A task recap is two blocks: ``task-digest`` reads the task, the ``task-recap`` agent answers a ``task.recap``.

The agent's launch is seam-injected (``run_op(launch=…)``): a double writes the receipt the runner asked
for, so the declared output's checks run with no process anywhere.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.core.compute.receipt import receipt_path
from flow_sdk.core.compute_op import run_op
from flow_sdk.schema.data_spec.compute_op_spec import ComputeOpSpec
from flow_sdk.schema.data_spec.io import save
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode, PromptResult
from flow_sdk.schema.data_spec.task_recap_spec import TaskPerson, TaskRecapSpec
from flow_sdk.tasks import recap

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

BLOCKS = Path(recap.__file__).parents[1] / "system_projects/flowpad_assistant/agentic-assets/compute_op"
NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
DIGEST = {"task": "t-1", "title": "Ship notes", "status": "to_do", "people": [{"id": "eran@x.com"}, {"id": "u-ami", "display_name": "Ami"}],
          "conversation": "c-1", "messages": [{"who": "Ami", "ago": "2d", "text": "Notes?"}]}
#: What the recap copies from the digest.
COPIED = {k: DIGEST[k] for k in ("task", "status", "conversation", "people")}


def _block(name: str) -> ComputeOpSpec:
    return ComputeOpSpec.model_validate(json.loads((BLOCKS / name / "compute_op.json").read_text()))


def _recap(tmp_path, *results: dict, prompts: list | None = None, where: list | None = None):
    """Run the block; each turn of the agent writes the next of ``results`` (the last one again after that)."""
    turns = list(results)

    async def launch(*, workdir: Path, prompt: str = "", **_kw) -> PromptResult:
        if prompts is not None:
            prompts.append(prompt)
        if where is not None:
            where.append(workdir)
        result = turns.pop(0) if len(turns) > 1 else turns[0]
        path = receipt_path(workdir, "task-recap")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"status": "done", "summary": "recapped", "data": {"value": result}}))
        return PromptResult.satisfied("The agent finished.", executor="agentic_process-p-1")

    return asyncio.run(run_op(_block("task-recap"), input=DIGEST, trusted=True, workdir=tmp_path,
                              platform="linux", launch=launch))


def test_the_recap_block_answers_a_typed_recap(tmp_path):
    where: list = []
    answer = _recap(tmp_path, {**COPIED, "summary": "Ami waits on the notes — send them?",
                               "actions": [{"label": "Nudge Ami", "message": "Ami, today.", "status": "waiting_reply"},
                                           {"label": "Hand to Ami", "assignee": "U-AMI"}]}, where=where)
    assert answer.exit_code is ExitCode.OK
    # It ran in a folder of its own, not the caller's, and left nothing behind.
    assert where[0] != tmp_path and not where[0].exists() and not (tmp_path / "steps").exists()
    value = answer.value
    assert isinstance(value, TaskRecapSpec)
    assert value.task == "t-1" and [a.label for a in value.actions] == ["Nudge Ami", "Hand to Ami"]


@pytest.mark.parametrize("bad, why", [
    ({"actions": [{"label": "Hand to Bob", "assignee": "bob@x.com"}]}, "not the id of one of people"),
    ({"conversation": None, "actions": [{"label": "Ask Ami", "message": "Ami?"}]}, "needs the task's conversation"),
    ({"actions": [{"label": "Do it now please", "status": "done"}]}, "word"),
    ({"actions": [{"label": "Close", "status": "done"}] * 4}, "at most 3"),
])
def test_a_recap_that_cannot_be_acted_on_is_not_a_value(tmp_path, bad, why):
    answer = _recap(tmp_path, {**COPIED, "summary": "Ami waits.", **bad})
    assert answer.exit_code is ExitCode.NOT_YET and answer.value is None
    assert why in answer.detail


def test_a_refused_recap_gets_one_more_turn_told_why(tmp_path):
    bad = {**COPIED, "summary": "Ami waits.", "actions": [{"label": "Close this task now", "status": "done"}]}
    good = {**COPIED, "summary": "Ami waits.", "actions": [{"label": "Close task", "status": "done"}]}
    prompts: list = []
    answer = _recap(tmp_path, bad, good, prompts=prompts)
    assert answer.exit_code is ExitCode.OK and len(prompts) == 2
    assert "Your result was not taken" in prompts[1] and "3 words at most" in prompts[1]


def test_the_digest_carries_the_task_its_people_and_its_last_messages(monkeypatch, tmp_path):
    task = SimpleNamespace(id="t-1", title="Ship notes", status="to_do", description="  the notes  ",
                           reporter="ami@x.com", sender_name="Ami", assignee="eran@x.com",
                           created_date=NOW - timedelta(days=3), conversation_id=None)
    said = [SimpleNamespace(sender=None, sender_name="Ami", sent_at=NOW - timedelta(hours=i), created_date=None, text=f"m{i}  x")
            for i in range(recap.MAX_MESSAGES, 0, -1)]

    async def messages(_conversation):
        return said

    monkeypatch.setattr(recap, "_messages", messages)
    digest = asyncio.run(recap.task_digest(task, me="eran@x.com", now=NOW))
    assert (digest.task, digest.age, digest.description, digest.conversation) == ("t-1", "3d", "the notes", None)
    assert [p.id for p in digest.people] == ["eran@x.com", "ami@x.com"]  # the reader first, nobody twice
    assert digest.messages[-1].model_dump() == {"who": "Ami", "ago": "1h", "text": "m1 x"}
    # It is mounted as the agent's input folder: a person's name with a space must not name a folder.
    save(digest.model_copy(update={"people": [TaskPerson(id="u-1", display_name="Ami Levy")]}), tmp_path / "input")
