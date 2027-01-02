"""Where work on an item runs, and the session the item comes back to.

One rule for every button that starts a worker on something (``start-worker``), for a prompt a person runs
from a message and for a live session they approve. The project is, in order:

1. the item's own; 2. its owner's (``Entity.project_owner``: a message's conversation, the session that wrote a
plan), and so on up; 3. ours for the sender's project (``share_target``); 4. that of the last session started
from it. None of them: the person is asked. A project that is gone, or has no folder here, counts as none, and
the project open on screen is never used.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, AsyncIterator, Iterable, NamedTuple, Optional

from flow_sdk.builtin.remote_worker_session import chat_scratch_workdir, project_folder, scratch_workdir
from flow_sdk.builtin.share_target import file_conversation, project_for_sender
from flow_sdk.db.drivers.sqlite.context_mirror import CONTEXT_TYPE
from flow_sdk.flowpad_types.enums import ProcessKind
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.context_relation_spec import CONTEXT_STARTED_KEY
from flow_sdk.schema.data_spec.worker_start_spec import ProjectChoiceSpec, WorkerStartedSpec
from flow_sdk.schema.types import EntityType

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.conversation import Conversation
    from flow_sdk.core.entity.entity_model import Entity

logger = logging.getLogger(__name__)


class WorkPlace(NamedTuple):
    """A project and the folder to run in; no project for a session's own temp folder, or "Skip project"."""

    project_id: Optional[str]
    folder: str


async def _owners(item: "Entity") -> AsyncIterator["Entity"]:
    """The item, its owner, its owner's owner… Each step is a lookup: stop at the one that answers."""
    seen: set[str] = set()
    at: Optional[Entity] = item
    while at is not None and str(at.typeid) not in seen:
        seen.add(str(at.typeid))
        yield at
        at = await at.project_owner() or await _arrived_in(at)


async def _arrived_in(item: "Entity") -> Optional["Entity"]:
    """The message part that brought something received (a transcript), which knows its conversation."""
    from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

    parts = await MessageAttachment.get_all(
        {
            "match": {"asset_type": item.get_type(), "asset_id": str(item.id)},
            "order_by": {"created_date": "desc"},
            "limit": 1,
        }
    )
    return parts[0] if parts else None


async def own_place(entity: "Entity") -> Optional[WorkPlace]:
    """A session's own folder, else its project's. A received session ran in a folder of the sender's."""
    received = getattr(entity, "received", False)
    folder = None if received else getattr(entity, "workdir", None) or getattr(entity, "cwd", None)
    if folder and not await asyncio.to_thread(Path(folder).is_dir):
        folder = None
    project_id = entity.id if entity.get_type() == EntityType.PROJECT.value else getattr(entity, "project_id", None)
    if not project_id:
        return WorkPlace(None, folder) if folder else None
    mount = await project_folder(project_id)
    return WorkPlace(str(project_id), folder or mount) if mount else None


async def work_place(item: "Entity") -> Optional[WorkPlace]:
    """Where work on ``item`` runs; None when a person has to say."""
    chain = []
    async for entity in _owners(item):
        if place := await own_place(entity):
            return place
        chain.append(entity)
    # One that ran in the temp folder was filed under the default project by its first turn: nobody chose that.
    temp = (str(chat_scratch_workdir()), str(scratch_workdir()))
    last = [session.project_id for session in await sessions_from(item) if session.workdir not in temp]
    for project_id in (*(project_for_sender(getattr(entity, "remote_project_id", None)) for entity in chain), *last):
        if folder := await project_folder(project_id):
            return WorkPlace(project_id, folder)
    return None


async def chosen_place(item: "Entity | None", choice: ProjectChoiceSpec, scratch: Path) -> WorkPlace | ApiResponse:
    """Where this run goes: what the person just chose, else the item's place; or the answer that nothing ran, which
    asks them for a project, or refuses one with no folder on this machine.

    A project they picked is kept for next time when the item had none; on one that has its own it is for this run
    only, as "Run (Skip project)" is."""
    if choice.skip_project:
        return WorkPlace(None, str(scratch))
    if not (project_id := choice.project_id):
        return (await work_place(item) if item is not None else None) or await _needs_project(item)
    folder = await project_folder(project_id)
    if folder is None:
        return ApiFailResponse(message="that project has no folder to run in", status_code=400)
    if item is not None:
        try:
            if await work_place(item) is None:
                await _remember(item, project_id)
        except Exception:  # noqa: BLE001 -- the run goes where they said, kept or not
            logger.exception("could not keep %s as the project of %s", project_id, item.typeid)
    return WorkPlace(project_id, folder)


async def _needs_project(item: "Entity | None") -> ApiResponse:
    """Nothing ran: the person says which project first. The project on the sender's computer is for the question's words."""
    chain = [entity async for entity in _owners(item)] if item is not None else []
    sent = next((entity for entity in chain if getattr(entity, "remote_project_id", None)), None)
    asked = WorkerStartedSpec(
        status="needs_project",
        sender_project_id=getattr(sent, "remote_project_id", None),
        sender_project_name=getattr(sent, "remote_project_name", None),
    )
    return ApiSuccessResponse(data=asked.model_dump())


async def _remember(item: "Entity", project_id: str) -> None:
    """File the item's conversation under the project, for the sender's next one too, and its tasks. Anything else
    is remembered by the session that starts there (``sessions_from``)."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.builtin.task import Task  # noqa: PLC0415

    chain = [entity async for entity in _owners(item)]
    tasks = [entity for entity in chain if isinstance(entity, Task)]
    conversation = next((entity for entity in chain if isinstance(entity, Conversation)), None)
    if conversation is not None:
        await file_conversation(conversation, project_id)
        tasks = tasks or await Task.of_conversation(str(conversation.id))
    project = await Project.get_one({"id": project_id})
    for task in tasks:
        if not await project_folder(task.project_id):
            task.project_id, task.project_name, task.project_root = (
                project_id,
                project.name,
                project.fs_storage_mount_path,
            )
            await task.save()


# ── sessions ────────────────────────────────────────────────────────────────


async def sessions_from(item: "Entity") -> list["AgenticProcess"]:
    """The sessions of this machine that were started from ``item``, the newest first."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.db.drivers.query import QueryFilter  # noqa: PLC0415

    # Ids first, each by an index: one query that asks for any of them reads every session there is.
    linked = _linked(item, "session")
    edges = await item.get_incoming_relationships(QueryFilter.parse({"type": CONTEXT_TYPE}))
    # A target written as ``<type>/<id>`` is no edge.
    unlinked = await AgenticProcess.local_rows({"target_typeid_str": _old_targets(item)[1]})
    ids = {
        *linked,
        *(str(edge.from_typeid.id) for edge in edges if edge.from_typeid.type == EntityType.AGENTIC_PROCESS.value),
        *(str(process.id) for process in unlinked),
    }
    return [p for p in await _newest_first(ids) if _is_linked(p, linked) or _started_from(p, item)]


async def _newest_first(ids: Iterable[str]) -> list["AgenticProcess"]:
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

    named = {"op": "$IN", "operands": ["id", sorted(ids)]}
    return await AgenticProcess.local_rows({"match": named, "order_by": {"created_date": "desc"}}) if ids else []


def _linked(item: "Entity", role: str) -> dict[str, Optional[str]]:
    """The sessions a conversation holds in this role, and those it holds in none, by id: a link from before roles."""
    if item.get_type() != EntityType.CONVERSATION.value:
        return {}
    sessions = item.context_of_type(EntityType.AGENTIC_PROCESS.value, bucket="shared")
    roles = {str(tid.id): (item.get_context_entry_data(tid) or {}).get("role") for tid in sessions}
    return {id_: held for id_, held in roles.items() if held in (role, None)}


def _is_linked(process: "AgenticProcess", linked: dict[str, Optional[str]]) -> bool:
    """A link with no role is the conversation's own session only when it was started as one; else it was shared in it."""
    role = linked.get(str(process.id), "")
    return process.process_type == ProcessKind.CONVERSATION if role is None else bool(role)


def _old_targets(item: "Entity") -> tuple[str, str]:
    """How a session named its item before the link had a mark: as an entity, or as ``<type>/<id>``."""
    return str(item.typeid), f"{item.get_type()}/{item.id}"


def _started_from(process: "AgenticProcess", item: "Entity") -> bool:
    entry = (process.shared_context_entity_data or {}).get(str(item.typeid))
    if (entry or {}).get(CONTEXT_STARTED_KEY):
        return True
    # A session from before the mark: one about its target, or a worker a person started on a message.
    of_type = item.get_type()
    if process.process_type == ProcessKind.ANALYSIS and of_type != EntityType.CONVERSATION.value:
        return process.target_typeid_str in _old_targets(item)
    if of_type != EntityType.FLOW_MESSAGE.value or process.process_type != ProcessKind.CONVERSATION:
        return False
    by_rule = (process.context_data or {}).get("automation")
    return item.typeid in process.shared_context_entities and not by_rule and not (entry or {}).get("role")


#: The key of the session that implements a conversation's plan: ``plan:<conversation id>``.
_PLAN = "plan:"


async def session_of(item: "Entity", key: str = "") -> Optional["AgenticProcess"]:
    """The session ``item`` comes back to, running or ended: the newest started from it that did not fail. ``key``
    names one kept apart from it (``SessionStartSpec.context_key``). A run is never come back to."""
    from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.session_status import is_session_error  # noqa: PLC0415

    if key:
        found = await AgenticProcess.local_rows({"match": {"context_key": key}, "order_by": {"created_date": "desc"}})
        if key.startswith(_PLAN):
            # One from before the key is the one its conversation links.
            found += await _newest_first([id_ for id_, role in _linked(item, "plan").items() if role])
    else:
        found = [p for p in await sessions_from(item) if not p.context_key and p.process_type != ProcessKind.EXECUTION]
    return next((p for p in found if not is_session_error(str(p.status or ""))), None)


async def link_started(process_id: str, conversation: "Conversation", key: str = "", owner=None) -> None:
    """A conversation learns the session started from it, as it does one that writes in it (``link_origin_session``):
    its own, or the one that implements its plan."""
    from flow_sdk.app.actions.notification_action import PLAN_ROLE, SESSION_ROLE  # noqa: PLC0415

    session = TypeId(type=EntityType.AGENTIC_PROCESS.value, id=process_id)
    role = PLAN_ROLE if key.startswith(_PLAN) else SESSION_ROLE
    async with type(conversation).held(str(conversation.id)) as stored:
        if stored is not None and stored.add_shared_context_entities(session, data=role, via="user"):
            await stored.save(owner)
