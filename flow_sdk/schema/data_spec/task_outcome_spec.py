"""What a message says happened to a person's task: a value the message carries.

``flow conversation send --task-id <id> --outcome <word>`` puts a ``task_outcome-<task id>`` TYPE_ID attachment
on the message. The machine that sends it and every machine it arrives on move that one task from it
(``help_task_status.act_on``): the message and the task's change are one thing that travels, not two writes.
A message without it changes no task.
"""

from __future__ import annotations

from typing import Any, ClassVar, Optional

from pydantic import field_validator

from flow_sdk.schema.data_spec.message_form_spec import _attachment, _carried
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.task_spec import TASK_OUTCOMES

TASK_OUTCOME_TYPE = "task_outcome"


class TaskOutcome(DataSpec):
    """One task, and the outcome word (``TASK_OUTCOMES``) its message gives it."""

    spec_kind: ClassVar[str] = "task.outcome"

    task_id: str
    outcome: str

    @field_validator("outcome")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in TASK_OUTCOMES:
            raise ValueError(f"no outcome {value!r} (one of {', '.join(TASK_OUTCOMES)})")
        return value


def outcome_attachment(outcome: TaskOutcome) -> dict:
    return _attachment(TASK_OUTCOME_TYPE, outcome.task_id, outcome.model_dump(mode="json"))


def outcome_in(attachments: Any) -> Optional[TaskOutcome]:
    """The outcome a message carries, if any. A malformed one reads as none."""
    return _carried(attachments, TASK_OUTCOME_TYPE, TaskOutcome)
