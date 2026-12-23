"""``task.digest`` and ``task.recap`` — a task as the recap agent reads it, and what it answers.

``task.digest`` is the ``task-digest`` block's output and the ``task-recap`` agent block's input: the
task and the end of its conversation. ``task.recap`` is that agent's declared output, the task-list
twin of ``session.recap``: one line to decide on, then actions. An action is not a prompt but up to
three deterministic updates applied in one click — a message in the task's conversation, a new
assignee, a new status. ``label`` is the button's text (three words at most). The recap carries the
task, its conversation and its people, so whatever shows it (the ``task.recap`` viewer) can act on it.
"""

from datetime import datetime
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
    #: The person the task goes to: the ``id`` of one of the recap's ``people``.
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


class TaskPerson(DataSpec):
    """Someone a task may go to. ``id`` is how it is handed to them: their email, else their hub user id."""

    spec_kind: ClassVar[str] = "task.person"

    id: str
    #: Not ``name``: a list element's ``name`` is its folder's name in a mounted input.
    display_name: str = ""


class TaskDigestMessage(DataSpec):
    spec_kind: ClassVar[str] = "task.digest.message"

    who: str = ""
    #: How long ago it was said: ``5h``, ``3d``.
    ago: str = ""
    text: str = ""


class TaskDigestSpec(DataSpec):
    spec_kind: ClassVar[str] = "task.digest"

    task: str
    title: str
    status: str
    description: str = ""
    opened_by: str = ""
    owner: str = ""
    age: str = ""
    #: Who the task may go to: the reader first, then who opened it, who holds it, its conversation's members.
    people: list[TaskPerson] = []
    #: The task's conversation, when it has one: only then can an action carry a message.
    conversation: str | None = None
    #: Its last messages, oldest first.
    messages: list[TaskDigestMessage] = []


class TaskRecapSpec(DataSpec):
    spec_kind: ClassVar[str] = "task.recap"

    #: The task it recaps, its status then, its conversation and its people — copied from the digest.
    task: str
    status: str = ""
    conversation: str | None = None
    people: list[TaskPerson] = []
    summary: str
    actions: list[TaskRecapAction] = Field(default=[], max_length=MAX_SUGGESTIONS)

    _line = field_validator("summary")(_one_line)

    @field_validator("conversation", mode="before")
    @classmethod
    def _no_conversation(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _actions_fit(self) -> "TaskRecapSpec":
        known = {p.id.strip().lower() for p in self.people}
        for action in self.actions:
            if action.assignee is not None and action.assignee.strip().lower() not in known:
                raise ValueError(f"action {action.label!r}: assignee {action.assignee!r} is not the id of one of people")
            if action.message is not None and self.conversation is None:
                raise ValueError(f"action {action.label!r}: a message needs the task's conversation, and it has none")
        return self


class TaskSavedRecapSpec(DataSpec):
    """A task's last recap as its row keeps it (``Task.recap``), and the task it was made from: what
    tells a recap that still holds from one the task has moved past."""

    spec_kind: ClassVar[str] = "task.recap.saved"

    recap: TaskRecapSpec
    #: When the task was read for it, not when the agent finished.
    at: datetime
    title: str = ""
    status: str = ""
    assignee: str | None = None
    assignee_id: str | None = None
    #: The conversation's ``message_count`` then; None for a task with no conversation.
    messages: int | None = None
