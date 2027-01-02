"""``start-worker`` — the one way a button starts a worker on something, or finds the session it already has.

- ``POST /api/v1/graph/<type>/<id>/start-worker``, a ``WorkerStartSpec``; answers a ``WorkerStartedSpec``.
- ``GET  /api/v1/graph/<type>/<id>/started-worker[?key=]``: the item's session, without starting one.

``POST /api/v1/graph/start-worker`` is the same for something that is not saved yet: it always asks for a project.
Which project and which session is ``builtin/work_place.py``.
"""

from __future__ import annotations

from typing import Optional

from pydantic import ValidationError

from flow_sdk.actions import action
from flow_sdk.app.actions.context_share_action import _resolve_target_entity
from flow_sdk.builtin.remote_worker_session import chat_scratch_workdir
from flow_sdk.builtin.work_place import WorkPlace, chosen_place, link_started, needs_project, session_of
from flow_sdk.core.entity.entity_model import Entity
from flow_sdk.flowpad_types.enums import ProcessKind
from flow_sdk.request_context.json_body import read_json_body
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.context_relation_spec import CONTEXT_STARTED_KEY, CONTEXT_VIA_KEY
from flow_sdk.schema.data_spec.spec import validation_summary
from flow_sdk.schema.data_spec.worker_start_spec import WorkerStartedSpec, WorkerStartSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

_starting = new_registry()
_TALKS = (EntityType.CONVERSATION.value, EntityType.FLOW_MESSAGE.value)


def _answer(status: str, process_id: str = "") -> ApiResponse:
    return ApiSuccessResponse(data=WorkerStartedSpec(status=status, process_id=process_id).model_dump())


async def start_worker(item: Optional[Entity], spec: WorkerStartSpec, owner=None) -> ApiResponse:
    """The item's session when it has one, else a new one in the item's project. A second click waits for the first."""
    key = spec.session.context_key or ""
    async with keyed_loop_lock(_starting, f"{item.typeid if item else ''}:{key}"):
        if item is not None and not spec.fresh and (found := await session_of(item, key)):
            return _answer("exists", str(found.id))
        try:
            place = (
                WorkPlace(None, spec.folder)
                if spec.folder
                else await chosen_place(item, spec.project_id or "", spec.skip_project, chat_scratch_workdir())
            )
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        if place is None:
            return await needs_project(item)
        return await (_start_agent if spec.agent else _start_session)(item, spec, place, owner)


async def _start_session(item: Optional[Entity], spec: WorkerStartSpec, place: WorkPlace, owner) -> ApiResponse:
    from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

    of_type = item.get_type() if item else ""
    conversation = item if of_type == EntityType.CONVERSATION.value else None
    if of_type == EntityType.FLOW_MESSAGE.value:
        conversation = await item.project_owner()
    kind = spec.kind or (ProcessKind.CONVERSATION if of_type in _TALKS else ProcessKind.ANALYSIS).value
    terminal = spec.pty_mode and kind != ProcessKind.CHAT
    listed = f"project-{place.project_id}" if place.project_id else None
    if kind != ProcessKind.CHAT:
        listed = str((conversation or item).typeid) if item else None
    said = spec.session
    about = [*((conversation.typeid,) if conversation else ()), *((item.typeid,) if item else ())]
    created = await (await ComputeNode.get_local()).create_session(
        {
            "context": {
                **said.context_data,
                "instructions": said.instructions,
                "context_key": said.context_key,
                "workdir": place.folder,
                "project_id": place.project_id,
                "worker_type": spec.worker,
                "process_type": kind,
                "output_format": None if terminal else "stream-json",
                "load_flowpad_assistant": True if kind != ProcessKind.EXECUTION else None,
                "target_typeid_str": (listed if spec.target is None else spec.target) or None,
                "shared_context_entities": list(dict.fromkeys([*map(str, about), *said.shared_context_entities])),
                "shared_context_entity_data": said.shared_context_entity_data,
                "started_from": str(item.typeid) if item else None,
                "launch_surface": spec.launch_surface,
            },
            "visible": terminal,
            "pty_mode": terminal,
            "launch_prompt": spec.prompt,
            "title": said.name or (conversation.title if conversation else ""),
            "theme": spec.theme,
        },
        owner,
    )
    if isinstance(created, ApiFailResponse):
        return created
    if conversation is item and conversation is not None:
        await link_started(created.data["id"], conversation, said.context_key or "", owner)
    return _answer("started", str(created.data["id"]))


async def _start_agent(item: Optional[Entity], spec: WorkerStartSpec, place: WorkPlace, owner) -> ApiResponse:
    """A session as a shipped agent; the plain one when this computer does not have that agent, or has it off."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
    from flow_sdk.builtin.shipped_lookup import by_name_preferring_this_install  # noqa: PLC0415

    agent = await by_name_preferring_this_install(Agent, spec.agent)
    if agent is None or not (agent.enabled and agent.shipped):
        return await _start_session(item, spec, place, owner)
    said = spec.session
    linked: dict = {}
    if item is not None:
        # With the session's first save: what goes on to start it saves the row it already holds.
        key, data = str(item.typeid), said.shared_context_entity_data
        mark = {**data.get(key, {}), CONTEXT_VIA_KEY: "user", CONTEXT_STARTED_KEY: True}
        linked = {
            "shared_context_entities": list(dict.fromkeys([key, *said.shared_context_entities])),
            "shared_context_entity_data": {**data, key: mark},
        }
    try:
        process = await agent.use(
            place.project_id,
            owner=owner,
            launch_surface=spec.launch_surface,
            start=said.model_copy(update=linked),
            worker_type=spec.worker,
            workdir=place.folder,
        )
    except Exception as exc:  # noqa: BLE001 -- refused, as the agent's own ``use`` action answers it
        return ApiFailResponse(message=f"use failed: {exc}")
    return _answer("started", str(process.id))


async def _item() -> Optional[Entity]:
    """What the request is about; None when it names nothing."""
    request_info = get_current_request_info()
    return await _resolve_target_entity() if request_info and request_info.target_entity_typeid else None


@action.post(action_name="start-worker", types="all")
async def start_worker_action() -> ApiResponse:
    request_info = get_current_request_info()
    body = await read_json_body(request_info)
    if isinstance(body, ApiFailResponse):
        return body
    try:
        spec = WorkerStartSpec.model_validate(body)
    except ValidationError as exc:
        return ApiFailResponse(message=validation_summary(exc), status_code=400)
    return await start_worker(await _item(), spec, request_info.someone_typeid)


@action.get(action_name="started-worker", types="all")
async def started_worker_action(key: str = "") -> ApiResponse:
    found = await session_of(await _resolve_target_entity(), key)
    return _answer("exists", str(found.id)) if found else _answer("none")
