"""The tag interface over HTTP: ``/api/v1/graph/tag/<call>``, one route per ``Tag`` call, same names and answers.

GET ``tree`` and ``usage`` take ``project`` and ``name`` as query parameters; the others take a JSON body with
``name``, ``project`` and the call's own fields. A refusal is a 400 with the sentence to show.
"""
from __future__ import annotations

import inspect
from typing import Any, Awaitable, Callable

from flow_sdk.actions import action
from flow_sdk.builtin.tag import Tag
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse


async def _answer(call: Callable[..., Awaitable[Any]]) -> ApiResponse:
    """``call`` with what the request says, as keywords; a missing or unknown one is the caller's mistake."""
    info = get_current_request_info()
    said = dict(info.request.query_params) if info.request.method == "GET" else await info.get_post_data()
    said = said if isinstance(said, dict) else {}
    try:
        inspect.signature(call).bind(**said)
    except TypeError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    try:
        value = await call(**said)
    except ValueError as exc:
        return ApiFailResponse(message=str(exc), status_code=400)
    return ApiSuccessResponse(data=value.model_dump(mode="json") if value is not None else None)


async def _edit(name: str, project: Any = None, **fields: Any) -> Tag:
    """Edit by name: in a project that only reads a shared definition, this makes the project's own first."""
    return await (await Tag.define(name, project=project)).edit(**fields)


async def _rename(name: str, new: str, project: Any = None) -> Any:
    return await Tag.rename(name, new, project=project)


@action.get(action_name="tree", types=["tag"])
async def tag_tree() -> ApiResponse:
    return await _answer(Tag.tree)


@action.get(action_name="usage", types=["tag"])
async def tag_usage() -> ApiResponse:
    return await _answer(Tag.usage)


@action.post(action_name="define", types=["tag"])
async def tag_define() -> ApiResponse:
    return await _answer(Tag.define)


@action.post(action_name="edit", types=["tag"])
async def tag_edit() -> ApiResponse:
    return await _answer(_edit)


@action.post(action_name="rename", types=["tag"])
async def tag_rename() -> ApiResponse:
    return await _answer(_rename)


@action.post(action_name="remove", types=["tag"])
async def tag_remove() -> ApiResponse:
    return await _answer(Tag.remove)
