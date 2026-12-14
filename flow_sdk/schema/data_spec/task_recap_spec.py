"""``task.recap`` — where a task stands, and up to three updates that would move it.

The task-list twin of ``session.recap``: one line to decide on, then actions. An action is not a
prompt but up to three deterministic updates applied in one click — a message in the task's
conversation, a new assignee, a new status. ``label`` is the button's text (three words at most).
"""

from typing import ClassVar, Literal

from pydantic import Field, field_validator, model_validator

from flow_sdk.schema.data_spec.recap_spec import MAX_SUGGESTIONS, _one_line, button_label
from flow_sdk.schema.data_spec.spec import DataSpec

#: The statuses an action may set — the ones a person picks from the task list.
ActionStatus = Literal["to_do", "in_progress", "waiting_reply", "done", "canceled"]


class TaskRecapAction(DataSpec):
    spec_kind: ClassVar[str] = "task.recap.action"

    label: str
    #: Said in the task's conversation, as the person.
    message: str | None = None
    #: The person the task goes to: an email or a hub user id, one of the people the recap was given.
    assignee: str | None = None
    status: ActionStatus | None = None

    _label = field_validator("label")(button_label)

    @field_validator("message", "assignee", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _does_something(self) -> "TaskRecapAction":
        if self.message is None and self.assignee is None and self.status is None:
            raise ValueError("an action updates at least one of message, assignee, status")
        return self


class TaskRecapSpec(DataSpec):
    spec_kind: ClassVar[str] = "task.recap"

    summary: str
    actions: list[TaskRecapAction] = Field(default=[], max_length=MAX_SUGGESTIONS)

    _line = field_validator("summary")(_one_line)
