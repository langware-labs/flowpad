from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, FrozenSet, List, Optional

from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.core import Entity, action
from flow_sdk.core.entity.own_icon import OwnIcon
from flow_sdk.core.entity.projected_fields import ProjectedFields
from flow_sdk.fs_store.origin.field import OriginField
from flow_sdk.fs_store.record_paths import shadow_dir_for
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.task_recap_spec import TaskSavedRecapSpec
from flow_sdk.schema.data_spec.task_spec import TaskKind, TaskStatus, TaskType


class Task(ProjectedFields, OwnIcon, Entity):
    type: str = APIField(default="task")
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
    # Who does it and who asked. The hub user id is the identity (``*_id``); the email is an address
    # only, set when known (a person the hub does not know yet, a row written before the ids).
    # Compare people with ``is_assignee`` / ``is_reporter``, never the fields.
    assignee_id: Optional[str] = APIField(None)
    assignee: Optional[str] = APIField(None)
    reporter_id: Optional[str] = APIField(None)
    reporter: Optional[str] = APIField(None)
    # A direct task invitation on this machine. Never accept a sender's receipt
    # or put the receiver's identity in a project file.
    received_by: Optional[str] = APIField(None, persist=Persist.FALSE, sharing=Sharing.PRIVATE)
    received_at: Optional[datetime] = APIField(None, persist=Persist.FALSE, sharing=Sharing.PRIVATE)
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
    #: The help desk (its hub project id) this task was asked of, set by the hub when the ticket opens. Unpicked,
    #: the task has no assignee: the desk holds it. A desk task is a task with this set; there is no desk kind.
    desk_id: Optional[str] = APIField(None)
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

    #: Where the task's folder is kept. ``repo`` (a person's task): in the project, in git.
    #: ``instance`` (one an agent delegated, a help desk ticket): in the record's own folder on this
    #: machine, never in a project's git tree. ``flow task keep`` moves one into the project.
    placement: str = APIField("repo", persist=Persist.TRUE, sharing=Sharing.PRIVATE)

    #: This machine's last recap of the task, and the run working on the next one (or the last that
    #: failed). Written only by ``flow_sdk/tasks/recap.py``: a save of an older copy keeps the stored ones.
    recap: Optional[TaskSavedRecapSpec] = APIField(None, persist=Persist.TRUE, sharing=Sharing.PRIVATE)
    recap_call: Optional[str] = APIField(None, persist=Persist.FALSE, sharing=Sharing.PRIVATE)
    projected_fields: ClassVar[FrozenSet[str]] = frozenset({"recap", "recap_call"})
    projection_writer: ClassVar[str] = "flow_sdk.tasks.recap.start_recap"

    @staticmethod
    def same_person(a_id: Optional[str], a_email: Optional[str], b_id: Optional[str], b_email: Optional[str]) -> bool:
        """Are these one person? The ids decide when both sides have one; else the emails do."""
        from flow_sdk.builtin.user import normalize_email  # noqa: PLC0415

        if a_id and b_id:
            return str(a_id) == str(b_id)
        a, b = normalize_email(a_email), normalize_email(b_email)
        return bool(a) and a == b

    def is_assignee(self, user_id: Optional[str] = None, email: Optional[str] = None) -> bool:
        return self.same_person(self.assignee_id, self.assignee, user_id, email)

    def is_reporter(self, user_id: Optional[str] = None, email: Optional[str] = None) -> bool:
        return self.same_person(self.reporter_id, self.reporter, user_id, email)

    def reporter_as(self, my_id: str | None, my_email: str | None) -> tuple[str | None, str | None]:
        """Who asked, as ``(id, email)``, when I am the one acting: me when nobody asked yet, and my id
        added to a reporter known only by my email. Anyone else stays as they are."""
        if not (self.reporter_id or self.reporter):
            return my_id or None, my_email or None
        if not self.reporter_id and self.is_reporter(None, my_email):
            return my_id or None, self.reporter
        return self.reporter_id, self.reporter

    @property
    def self_assigned(self) -> bool:
        """The person who asked is the person who does it: one author, nothing to hand over."""
        return bool(self.assignee_id or self.assignee) and self.is_assignee(self.reporter_id, self.reporter)

    def own_file_root(self) -> Optional[Path]:
        return shadow_dir_for("task", self.id) if self.placement == "instance" else None

    async def save(self, owner=None, notify: bool = True) -> "Task":
        """Save, and record a local change of status, assignee, title or description as history
        (``task_changes``)."""
        from flow_sdk.builtin import task_changes  # noqa: PLC0415
        from flow_sdk.core.entity.entity_model import store_suppressed  # noqa: PLC0415

        unread = self.description is None and not self.is_expanded_blobs()
        if unread and not store_suppressed():
            # A row is read without its description, and a save renders task.md whole: read it first,
            # or the save empties the document. (A re-index writes no file: there the file is right.)
            await self.expand_blobs()
        before = await task_changes.before(self, description=not unread)
        saved = await super().save(owner, notify)
        if before is not None:
            await task_changes.record(saved, before)
        return saved

    async def _after_hub_create_conflict(self, with_create: dict) -> None:
        """A first share whose reply was lost is answered 409 on the retry: write the assignee stamps the
        create body carried onto the row, before anyone is invited to it. Raises ``HubError``."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        if with_create:
            await HubProxy.call("PUT", self.get_type(), str(self.id), payload=with_create, strict=True)

    # ── the task's links: context edges, nothing else (docs/collab/task-model.md) ──
    #: The private entry naming the session that asked for the task — where its news is answered.
    REPORTER_SESSION: ClassVar[str] = "reporter_session"

    def _linked_id(self, entity_type: str) -> Optional[str]:
        ref = self.first_context_of_type(entity_type, bucket="shared")
        return str(ref.id) if ref is not None and ref.id else None

    @property
    def conversation_id(self) -> Optional[str]:
        """The one conversation this task lives in: its ``conversation-<id>`` shared context entry, which
        the save mirrors as the edge ``of_conversation`` asks for and which travels with the task."""
        return self._linked_id("conversation")

    @property
    def message_id(self) -> Optional[str]:
        """The message the task was made from ("Task it"), the same way."""
        return self._linked_id("flow_message")

    def link_conversation(self, conversation_id: Optional[str]) -> None:
        """Put the task in ``conversation_id`` — and out of any other: a task has at most one."""
        self.remove_shared_context_entities(*self.context_of_type("conversation", bucket="shared"))
        if conversation_id:
            self.add_shared_context_entities(TypeId(type="conversation", id=str(conversation_id)))

    @property
    def reporter_session(self) -> str:
        """``<type>-<id>`` of the session the task was asked from, or ""."""
        data = self.private_context_entity_data or {}
        return next((key for key, entry in data.items() if (entry or {}).get("role") == self.REPORTER_SESSION), "")

    @classmethod
    async def of_conversation(cls, conversation_id: str, **match) -> "list[Task]":
        """The tasks of a conversation, oldest first. A task with no edge to it is simply not here."""
        from flow_sdk.db.drivers.query import EdgeTest, ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        tests = [EdgeTest.match(TypeId(type="conversation", id=str(conversation_id)))]
        tests += [ExpressionNode(operands=[field, value]) for field, value in match.items()]
        asked = QueryFilter(match=ExpressionNode(op=QueryOp.AND, operands=tests), order_by={"created_date": "asc"})
        return await cls.get_all(asked) or []

    @action.post(action_name="start-recap")
    async def start_recap_action(self) -> ApiResponse:
        """Recap this task on this machine. Answers the call at work; the recap lands on the row (``recap``)."""
        from flow_sdk.tasks.recap import start_recap  # noqa: PLC0415

        try:
            record = await start_recap(self)
        except LookupError as exc:
            return ApiFailResponse(message=str(exc), status_code=404)
        return ApiSuccessResponse(data=record.model_dump(mode="json"))

    @action.get(action_name="recap-call")
    async def recap_call_action(self) -> ApiResponse:
        """The run named by ``recap_call``, as it stands; null when there is none. Starts nothing."""
        from flow_sdk.tasks.recap import recap_call  # noqa: PLC0415

        record = await recap_call(self)
        return ApiSuccessResponse(data=record.model_dump(mode="json") if record else None)

    async def after_own_hub_update(self, before: "Task") -> None:
        """An edit made here but held by the hub (an assignee's move) is still a local change: its history."""
        from flow_sdk.builtin import task_changes  # noqa: PLC0415

        if self.owner:
            return
        await task_changes.record(self, task_changes.snapshot(before))

    async def find_existing_for_create(self) -> "Task | None":
        """One message, at most one task: a create for a message already made a task ("Task it")
        answers with that task — a double click, a second tab, or Send racing the bubble."""
        from flow_sdk.db.drivers.query import EdgeTest, QueryFilter  # noqa: PLC0415

        if not self.message_id:
            return None
        made = EdgeTest.match(TypeId(type="flow_message", id=self.message_id))
        return next(iter(await Task.get_all(QueryFilter(match=made, limit=1))), None)

    # ── a delegated task: the task ledger (``flow_sdk/tasks/ledger.py`` is the one writer) ──
    #: Who asked for it, as a typed ref: ``agent:<id>`` / ``user:<id>``.
    creator: Optional[str] = APIField(None)
    #: Who does it: ``subagent:<name>`` / ``agent:<id>`` / ``user:<email>``. Not ``assignee``,
    #: which stays the human share field.
    owner: Optional[str] = APIField(None)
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
