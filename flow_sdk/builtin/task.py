from datetime import datetime
from typing import Any, ClassVar, List, Optional

from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.core import Entity
from flow_sdk.fs_store.origin.field import OriginField
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.task_spec import TaskKind, TaskStatus, TaskType


class Task(Entity):
    type: str = APIField(default="task")
    #: Where a task came from is its context: the conversation and the message can list it.
    context_fields: ClassVar[dict[str, str]] = {
        "origin_conversation": "origin:conversation",
        "origin_message": "origin:flow_message",
    }
    title: str = APIField("")
    # Task is a folder-backed markdown asset (see task_type_info): asset_ref is
    # the ``tasks/<name>/`` folder holding ``task.md`` + inner ``spec.md``.
    asset_ref: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    description: Optional[str] = APIField(None, blob=True)
    status: str = APIField(TaskStatus.TO_DO)
    last_viewed_at: Optional[datetime] = APIField(None)
    due_at: Optional[datetime] = APIField(None)
    archived_at: Optional[datetime] = APIField(None)
    start_date: Optional[datetime] = APIField(None)
    ttl: Optional[int] = APIField(None)
    target_entity: Optional[str] = APIField(None)
    assignee: Optional[str] = APIField(None)
    reporter: Optional[str] = APIField(None)
    workspace_id: Optional[str] = APIField(None)  # Should be a reference to organisation entity
    task_type: str = APIField(TaskType.TASK)
    # GROUP-ONLY (``create_group_task`` is the sole writer of both): ``group`` =
    # the overview task that owns one child ("member task") per contacts-group
    # member; children stay ``standard``. Handing a task to ONE person does NOT
    # touch these — that is a plain share (``task_assign_action``), one row, no
    # flip. Anything reading them is rendering the group surface.
    kind: str = APIField(TaskKind.STANDARD)
    # Name of the contacts group a ``group`` task was fanned out to — shown as
    # "Owner: <group_name>" on the overview task. Stamped by create-group-task.
    group_name: Optional[str] = APIField(None)
    # Generic sub-task pointer; "" = top-level. NOT group vocabulary: the asset
    # tree nests any task under any task with it, and ``search.py`` exports it for
    # that. A group's member task is one USE of it, and such a child owns only its
    # status — every display field resolves from the parent at render time.
    parent_id: str = APIField("")
    # The member's deliverable (repo / PR / doc / app URL) is NOT a field — a
    # member records it as a standard ``Comment`` on their member task ("The
    # task is done. Submission url is: <url>", with the url also in the
    # comment's ``data``). A comment on a hub-remote member task auto-shares to
    # the hub, and the owner (authorized on the child) pulls it during
    # ``sync-group`` — see ``group_task_action._sync_group_owner``.
    priority: Optional[str] = APIField(None)
    shared_by_id: Optional[str] = APIField(None)
    spec_type: Optional[str] = APIField(None)
    my_process_id: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    shared_process_id: Optional[str] = APIField(None)
    # NOTE: spec_id, conversation_id, links — moved into the unified
    # ``context_entities`` list on the base ``Entity``. Read via
    # ``task.first_context_of_type('spec')`` / ``task.first_context_of_type('conversation')``;
    # mutate via ``task.add_context_entity(...)`` / ``task.remove_context_entity(...)``.

    # Promoted from former `metadata` blob — first-class fields.
    active_form: Optional[str] = APIField(None)
    analysis_json_path: Optional[str] = APIField(None)
    analysis_path: Optional[str] = APIField(None)
    artifacts: Optional[List[Any]] = APIField(None)
    classification_category: Optional[str] = APIField(None)
    classification_command: Optional[str] = APIField(None)
    classification_path: Optional[str] = APIField(None)
    classification_title: Optional[str] = APIField(None)
    command: Optional[str] = APIField(None)
    completed_at: Optional[datetime] = APIField(None)
    error_fingerprint: Optional[str] = APIField(None)
    folder_name: Optional[str] = APIField(None)
    output_dir: Optional[str] = APIField(None)
    process_id: Optional[str] = APIField(None)
    project_name: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    project_root: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    origin: OriginField = APIField(None, sharing=Sharing.PRIVATE)
    recipient_email: Optional[str] = APIField(None)
    result_uname: Optional[str] = APIField(None)
    sender_email: Optional[str] = APIField(None)
    sender_name: Optional[str] = APIField(None)
    session_id: Optional[str] = APIField(None)
    skill_name: Optional[str] = APIField(None)
    skill_path: Optional[str] = APIField(None)
    skill_scope: Optional[str] = APIField(None)
    task_type_label: Optional[str] = APIField(None)
    team_space_id: Optional[str] = APIField(None)
    worker_session_id: Optional[str] = APIField(None)

    #: Where the row lives. ``repo`` (a person's task): a folder asset in the project, in git.
    #: ``instance`` (a task an agent delegated): the DB and this machine's record shadow only —
    #: runtime bookkeeping never touches the project's git tree. ``flow task keep`` promotes one.
    placement: str = APIField("repo", persist=Persist.TRUE, sharing=Sharing.PRIVATE)

    def is_file_backed(self) -> bool:
        return bool(self.asset_ref) or self.placement != "instance"

    async def save(self, owner=None, notify: bool = True) -> "Task":
        """Save, and record a local change of status, assignee or title as history (``task_changes``)."""
        from flow_sdk.builtin import task_changes  # noqa: PLC0415

        self.sync_conversation_link()
        before = await task_changes.before(self)
        saved = await super().save(owner, notify)
        if before is not None:
            await task_changes.record(saved, before)
        return saved

    def linked_conversation(self) -> Optional[str]:
        """The conversation this task lives in: the local link, else the one its shared context names."""
        if self.origin_conversation:
            return self.origin_conversation
        for ref in self.shared_context_entities or []:
            if getattr(ref, "type", None) == "conversation" and ref.id:
                return str(ref.id)
        return None

    def sync_conversation_link(self) -> None:
        """One task, one conversation, on both machines. ``origin_conversation`` is a local field the hub
        does not keep, so the link also travels as ``conversation-<id>`` in the task's shared context; a
        received task takes its local link from there."""
        conversation_id = self.linked_conversation()
        if not conversation_id:
            return
        self.origin_conversation = conversation_id
        self.add_shared_context_entities(TypeId(type="conversation", id=conversation_id))

    def remove_shared_context_entities(self, *type_ids) -> bool:
        """Taking the task's conversation out of its shared context unlinks it: the link and the entry
        are one fact, and the next save would otherwise put the entry back from the link."""
        held = self._context_holds_link()
        changed = super().remove_shared_context_entities(*type_ids)
        if held and not self._context_holds_link():
            self.origin_conversation = None
        return changed

    def _context_holds_link(self) -> bool:
        linked = self.origin_conversation
        return bool(linked) and any(
            r.type == "conversation" and str(r.id) == linked for r in self.shared_context_entities or []
        )

    async def after_own_hub_update(self, before: "Task") -> None:
        """An edit made here but held by the hub (an assignee's move) is still a local change: its history."""
        from flow_sdk.builtin import task_changes  # noqa: PLC0415

        if self.owner:
            return
        await task_changes.record(self, {field: getattr(before, field, None) for field in task_changes.TRACKED})

    async def find_existing_for_create(self) -> "Task | None":
        """One message, at most one task: a create for a message already made a task ("Task it")
        answers with that task — a double click, a second tab, or Send racing the bubble."""
        if not self.origin_message:
            return None
        return next(iter(await Task.get_all({"origin_message": self.origin_message})), None)

    # ── a delegated task: the task ledger (``flow_sdk/tasks/ledger.py`` is the one writer) ──
    #: Who asked for it, as a typed ref: ``agent:<id>`` / ``user:<id>``.
    creator: Optional[str] = APIField(None)
    #: Who does it: ``subagent:<name>`` / ``agent:<id>`` / ``user:<email>``. Not ``assignee``,
    #: which stays the human share field.
    owner: Optional[str] = APIField(None)
    #: The conversation the request came from — where the creator reports back. For a task handed to
    #: a person (``Task.assign``) it is the conversation it was asked in, which opening the task opens.
    #: PRIVATE: a local row id — a shared task's hub copy has no such field, and a save round-tripped
    #: through the hub would otherwise come back without it.
    origin_conversation: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    #: The message it was made from ("Task it" on a conversation message) — PRIVATE for the same
    #: reason as ``origin_conversation``: a local row id. One message, at most one task.
    origin_message: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)
    #: The creator's session (its process's target — a conversation, or its chat) — where task news
    #: wakes it, so it answers with the memory of the request.
    origin_session: Optional[str] = APIField(None)
    budget_usd: Optional[float] = APIField(None)
    budget_turns: Optional[int] = APIField(None)
    cost_usd: Optional[float] = APIField(None)
    #: The outcome in a sentence or two; files ride ``artifacts`` / ``output_dir``.
    result: Optional[str] = APIField(None)

    # NOTE: per-subclass implicit context projections (project_id /
    # assignee / my_process_id / shared_process_id) used to live here as
    # ``_direct_fields_as_typeids``. Implicit projection moved entirely to
    # the backend base (``Entity.get_implicit_private_context_entities``);
    # ``project_id`` is now projected automatically for every entity that
    # has one, so Task gets the project chip for free. The other former
    # projections (assignee / my_process_id / shared_process_id) were
    # dropped per "base returns project_id only for now". Reintroduce them
    # by overriding ``get_implicit_private_context_entities`` on Task and
    # calling ``super()`` if there's a confirmed UX need.
